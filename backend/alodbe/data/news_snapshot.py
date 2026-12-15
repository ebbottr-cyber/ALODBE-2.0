"""Read an explicitly supplied local news snapshot; no network requests or scraping."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import urlsplit

MAX_BYTES = 256 * 1024
MAX_ITEMS = 50
MAX_AGE = timedelta(minutes=30)


def _stamp(value: str) -> datetime:
    stamp = datetime.fromisoformat(value)
    if stamp.utcoffset() is None:
        raise ValueError("news_timestamp_requires_timezone")
    return stamp.astimezone(UTC)


def read_news(path: Path, now: datetime) -> dict:
    base = {
        "status": "not_configured",
        "source": None,
        "updated_at": None,
        "items": [],
        "publisher_verified": False,
        "network_used": False,
    }
    try:
        with path.open("rb") as stream:
            raw = stream.read(MAX_BYTES + 1)
    except FileNotFoundError:
        return base
    except OSError:
        return {**base, "status": "invalid"}
    try:
        if len(raw) > MAX_BYTES:
            raise ValueError("news_snapshot_size_limit")
        data = json.loads(raw)
        if data["schema"] != "alodbe.news_snapshot.v1":
            raise ValueError("news_schema_mismatch")
        source = data["source"]
        permission = data["permission_ref"]
        if not all(isinstance(v, str) and 0 < len(v.strip()) <= 200 for v in (source, permission)):
            raise ValueError("news_source_permission_missing")
        stamp = _stamp(data["updated_at"])
        age = now.astimezone(UTC) - stamp
        if not timedelta(0) <= age <= MAX_AGE:
            return {**base, "status": "stale", "updated_at": stamp.isoformat()}
        items = data["items"]
        if not isinstance(items, list) or len(items) > MAX_ITEMS:
            raise ValueError("news_item_limit")
        rows = []
        seen = set()
        for item in items:
            title, url, publisher = (item[k] for k in ("title", "url", "publisher"))
            if not all(
                isinstance(v, str) and v.strip() and len(v) <= cap
                for v, cap in ((title, 300), (url, 2000), (publisher, 120))
            ):
                raise ValueError("news_item_fields_invalid")
            parsed = urlsplit(url)
            if (
                parsed.scheme != "https"
                or not parsed.hostname
                or parsed.username
                or parsed.password
                or any(ord(c) < 33 for c in url)
                or url in seen
            ):
                raise ValueError("news_item_url_invalid_or_duplicate")
            seen.add(url)
            published = _stamp(item["published_at"])
            if published > stamp:
                raise ValueError("news_item_future")
            if stamp - published > timedelta(days=3):
                continue
            rows.append(
                {
                    "title": title,
                    "url": url,
                    "publisher": publisher,
                    "published_at": published.isoformat(),
                }
            )
        rows.sort(key=lambda r: r["published_at"], reverse=True)
        return {
            **base,
            "status": "local_snapshot",
            "source": source,
            "updated_at": stamp.isoformat(),
            "items": rows[:20],
        }
    except (ValueError, KeyError, TypeError, AttributeError, OverflowError):
        return {**base, "status": "invalid"}
