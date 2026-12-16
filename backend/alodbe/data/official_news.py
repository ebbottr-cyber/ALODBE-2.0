"""Bounded on-demand headline reads from first-party announcements."""

import json
import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from http.client import HTTPException
from pathlib import Path
from threading import Lock
from time import monotonic
from typing import Literal
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from xml.etree import ElementTree as ET
from zoneinfo import ZoneInfo

Region = Literal["tr", "europe", "us", "binance_usdm", "solana"]
MAX_BYTES = 512 * 1024
MAX_AGE = timedelta(days=30)
STALE_WINDOW = timedelta(hours=24)
REFRESH_SECONDS = 120
ISTANBUL = ZoneInfo("Europe/Istanbul")


@dataclass(frozen=True)
class Source:
    id: str
    publisher: str
    region: Region
    url: str


SOURCES = (
    Source(
        "tcmb",
        "TCMB",
        "tr",
        "https://www.tcmb.gov.tr/wps/wcm/connect/TR/TCMB+TR/Main+Menu/Duyurular/Basin/{year}",
    ),
    Source("ecb", "ECB", "europe", "https://www.ecb.europa.eu/rss/press.html"),
    Source("sec", "SEC", "us", "https://www.sec.gov/news/pressreleases.rss"),
    Source("bea", "BEA", "us", "https://apps.bea.gov/rss/rss.xml"),
    Source(
        "binance_usdm",
        "Binance",
        "binance_usdm",
        "https://www.binance.com/bapi/composite/v1/public/cms/article/list/query"
        "?type=1&pageNo=1&pageSize=20&catalogId=48",
    ),
    Source("solana", "Solana", "solana", "https://solana.com/news/rss.xml"),
)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def download(url: str) -> bytes:
    request = Request(
        url, headers={"User-Agent": "ALODBE Research/2.0", "Accept-Encoding": "identity"}
    )
    deadline = monotonic() + 5
    result = bytearray()
    with build_opener(NoRedirect()).open(request, timeout=3) as response:
        while chunk := response.read1(min(16_384, MAX_BYTES + 1 - len(result))):
            result.extend(chunk)
            if len(result) > MAX_BYTES or monotonic() >= deadline:
                raise ValueError("news_feed_limit")
    return bytes(result)


class TcmbAnnouncements(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.rows: list[tuple[str, str, str]] = []
        self.link: tuple[str, str] | None = None
        self.in_date = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = dict(attrs)
        href = values.get("href") or ""
        if tag == "a" and re.fullmatch(
            r"/wps/wcm/connect/TR/TCMB\+TR/Main\+Menu/Duyurular/Basin/\d{4}/DUY\d{4}-\d+", href
        ):
            self.link = (values.get("title") or "", href)
        if tag == "div" and values.get("class") == "collection-tag":
            self.in_date = True

    def handle_data(self, data: str) -> None:
        if self.in_date and self.link and re.fullmatch(r"\d{2}/\d{2}/\d{4}", data.strip()):
            self.rows.append((*self.link, data.strip()))
            self.link = None

    def handle_endtag(self, tag: str) -> None:
        if tag == "div":
            self.in_date = False


def event_kind(title: str) -> str:
    lower = title.casefold()
    if any(
        fragment in lower
        for fragment in ("faiz oranlarına", "monetary policy decisions", "policy rate")
    ):
        return "rates"
    if any(
        fragment in lower for fragment in ("likidite yönetimi", "macroprudential", "makroihtiyati")
    ):
        return "liquidity"
    if any(
        fragment in lower for fragment in ("gross domestic product", "personal income and outlays")
    ):
        return "economic_data"
    return "announcement"


def binance_entries(body: str) -> list[tuple[str, str, datetime]]:
    payload = json.loads(body)
    try:
        catalogs = payload["data"]["catalogs"]
        articles = next(row["articles"] for row in catalogs if row["catalogId"] == 48)
        if payload["code"] != "000000" or not isinstance(articles, list):
            raise ValueError("invalid_binance_news")
    except (KeyError, TypeError, StopIteration) as exc:
        raise ValueError("unknown_binance_news_format") from exc

    entries = []
    for article in articles[:20]:
        if not isinstance(article, dict):
            continue
        title, code, stamp = (article.get(key) for key in ("title", "code", "releaseDate"))
        if not isinstance(title, str) or not isinstance(code, str):
            continue
        lower = title.casefold()
        if not (
            ("futures" in lower or "perpetual" in lower)
            and any(quote in lower for quote in ("usdⓢ", "usdt", "usdc", "usd-m"))
            and "coin-m" not in lower
            and re.fullmatch(r"[a-f0-9]{32}", code)
            and type(stamp) is int
            and 0 < stamp < 4_102_444_800_000
        ):
            continue
        entries.append(
            (
                title,
                f"https://www.binance.com/en/support/announcement/detail/{code}",
                datetime.fromtimestamp(stamp / 1000, UTC),
            )
        )
    return entries


def parse(source: Source, raw: bytes, now: datetime) -> list[dict]:
    # Accept ASCII and UTF-8 feeds. Disallow DTDs with entities before XML parsing.
    body = raw.decode("utf-8-sig")
    today = now.astimezone(ISTANBUL).date()
    if source.id == "tcmb":
        parser = TcmbAnnouncements()
        parser.feed(body)
        if not parser.rows:
            raise ValueError("unknown_tcmb_format")
        entries = parser.rows
    elif source.id == "binance_usdm":
        entries = binance_entries(body)
    else:
        if re.search(r"<!\s*(DOCTYPE|ENTITY)\b", body, re.IGNORECASE):
            raise ValueError("disallowed_xml")
        channel = ET.fromstring(body).find("channel")
        if channel is None:
            raise ValueError("missing_rss_channel")
        entries = [
            (item.findtext("title", ""), item.findtext("link", ""), item.findtext("pubDate", ""))
            for item in channel.findall("item")[:100]
        ]

    official_host = urlsplit(source.url).hostname
    hosts = {official_host, "www.bea.gov"} if source.id == "bea" else {official_host}
    output = []
    for title, href, raw_date in entries[:100]:
        url = urljoin(source.url, href.strip())
        parts = urlsplit(url)
        title = " ".join(title.split())
        if (
            not title
            or len(title) > 300
            or len(url) > 2000
            or parts.scheme != "https"
            or parts.hostname not in hosts
            or parts.username
            or parts.password
            or not href.strip()
            or any(ord(char) < 33 for char in href.strip())
        ):
            continue
        published_at = None
        try:
            if source.id == "tcmb":
                day = datetime.strptime(raw_date, "%d/%m/%Y").date()
                if not timedelta(0) <= today - day <= MAX_AGE:
                    continue
            else:
                stamp = (
                    raw_date if isinstance(raw_date, datetime) else parsedate_to_datetime(raw_date)
                )
                if stamp.utcoffset() is None or not timedelta(0) <= now - stamp <= MAX_AGE:
                    continue
                day = stamp.astimezone(ISTANBUL).date()
                published_at = stamp.astimezone(UTC).isoformat()
        except (ValueError, OverflowError):
            continue
        output.append(
            {
                "title": title,
                "url": url,
                "publisher": source.publisher,
                "published_at": published_at,
                "published_on": day.isoformat(),
                "region": source.region,
                "event_kind": event_kind(title),
                "source_state": "ready",
            }
        )
    return output


class OfficialNews:
    def __init__(self, approvals: Path | None = None) -> None:
        self._approvals = approvals
        self._locks = {source.id: Lock() for source in SOURCES}
        self._results: dict[str, tuple[float, datetime | None, list[dict], str]] = {}

    def _approved(self, now: datetime) -> set[str]:
        if self._approvals is None:
            return set()
        try:
            with self._approvals.open("rb") as stream:
                raw = stream.read(16_385)
            if len(raw) > 16_384:
                return set()
            plan = json.loads(raw)
            if plan["schema"] != "alodbe.official_news_approvals.v1":
                return set()
            return {
                source_id
                for source_id, entry in plan["sources"].items()
                if isinstance(entry["permission_ref"], str)
                and 0 < len(entry["permission_ref"].strip()) <= 200
                and date.fromisoformat(entry["approved_until_utc"]) >= now.astimezone(UTC).date()
            }
        except (OSError, ValueError, TypeError, AttributeError, KeyError):
            return set()

    def _read(self, source: Source, now: datetime) -> tuple[dict, list[dict]]:
        with self._locks[source.id]:
            expiry, stamp, items, status = self._results.get(
                source.id, (0, None, [], "unavailable")
            )
            if monotonic() >= expiry:
                retry = REFRESH_SECONDS
                try:
                    year = now.astimezone(ISTANBUL).year
                    items = parse(source, download(source.url.format(year=year)), now)
                    stamp, status = now, "ready"
                except (OSError, URLError, ValueError, ET.ParseError, HTTPException) as exc:
                    if isinstance(exc, HTTPError):
                        with exc:
                            if exc.code in (403, 429):
                                retry = 600
                            raw = exc.headers.get("Retry-After") if exc.headers else None
                            try:
                                if raw and raw.isascii() and raw.isdigit():
                                    retry = max(retry, float(raw))
                                elif raw:
                                    wait = (parsedate_to_datetime(raw) - now).total_seconds()
                                    retry = max(retry, wait)
                            except (ValueError, TypeError, OverflowError):
                                pass
                    status = "stale" if stamp and now - stamp < STALE_WINDOW else "unavailable"
                    if status == "unavailable":
                        items = []
                self._results[source.id] = (monotonic() + retry, stamp, items, status)
            return (
                {
                    "id": source.id,
                    "publisher": source.publisher,
                    "region": source.region,
                    "status": status,
                    "fetched_at": stamp.isoformat() if stamp else None,
                },
                [{**item, "source_state": status} for item in items],
            )

    def read(self, now: datetime, region: Region | None) -> tuple[list[dict], list[dict]]:
        sources = [source for source in SOURCES if region is None or source.region == region]
        approved_ids = self._approved(now)
        active = [source for source in sources if source.id in approved_ids]
        pairs = []
        if active:
            with ThreadPoolExecutor(max_workers=len(active)) as pool:
                pairs = list(pool.map(lambda source: self._read(source, now), active))
        states = {state["id"]: state for state, _ in pairs}
        status = [
            states.get(
                source.id,
                {
                    "id": source.id,
                    "publisher": source.publisher,
                    "region": source.region,
                    "status": "not_approved",
                    "fetched_at": None,
                },
            )
            for source in sources
        ]
        return status, [item for _, items in pairs for item in items]


def merge_news(local: dict, official: OfficialNews, now: datetime, region: Region | None) -> dict:
    sources, items = official.read(now, region)
    regions = {
        "bist": "tr",
        "xetra": "europe",
        "nasdaq": "us",
        "nyse": "us",
        "binance_futures": "binance_usdm",
        "bealod_solana": "solana",
    }
    for item in local["items"]:
        impact = item.get("strategy_impact")
        item_region = regions.get(impact["market_id"]) if impact else None
        if region is None or region == item_region:
            items.append(
                {
                    **item,
                    "published_on": datetime.fromisoformat(item["published_at"])
                    .astimezone(ISTANBUL)
                    .date()
                    .isoformat(),
                    "region": item_region,
                    "source_state": "local_snapshot",
                    "event_kind": event_kind(item["title"]),
                }
            )
    deduplicated: dict[str, dict] = {}
    for item in items:
        previous = deduplicated.get(item["url"])
        if previous is None:
            deduplicated[item["url"]] = item
        elif item.get("strategy_impact"):
            deduplicated[item["url"]] = {**previous, "strategy_impact": item["strategy_impact"]}
    return {
        "items": sorted(
            deduplicated.values(),
            key=lambda item: (item["published_on"], item["published_at"] or ""),
            reverse=True,
        )[:50],
        "sources": sources,
        "operator_snapshot_status": local["status"],
        "observed_at": now.isoformat(),
        "execution_allowed": False,
    }
