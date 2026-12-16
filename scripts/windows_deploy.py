"""Windows install and in-place update. No service, firewall or scheduled-task edits.

``install`` creates a fresh, separate directory. ``update`` replaces the code of an
existing install after a verified backup, migrates its own database, checks that the
ledger and the V131 history are unchanged and rolls back on any failure.
"""

from __future__ import annotations

import argparse
import ctypes
import hashlib
import http.client
import json
import os
import re
import runpy
import secrets
import shutil
import socket
import sqlite3
import stat
import subprocess
import sys
import threading
import time
import venv
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath

SOURCE = Path(__file__).resolve().parent.parent
SCHEMA = "alodbe.windows_release.v1"
RUNTIME = "install-receipt.json"
FULL_EXTRAS = "ai-lightgbm,ai-river,ai-qlib,ai-torch,ai-rl,ai-vectorbt,ai-nautilus"
FULL_LOCK = "backend/requirements/windows-py312-full.lock"
BUILD_LOCK = "backend/requirements/windows-py312-build.lock"
GIB = 1024**3
OPERATOR_SCHEMA = "alodbe.operator_config.v5"
V4_OPERATOR_SCHEMA = "alodbe.operator_config.v4"
V3_OPERATOR_SCHEMA = "alodbe.operator_config.v3"
V2_OPERATOR_SCHEMA = "alodbe.operator_config.v2"
LEGACY_OPERATOR_SCHEMA = "alodbe.operator_config.v1"
EQUITY_MARKETS = ("bist", "nasdaq", "nyse", "xetra")
UNIVERSE_RE = re.compile(
    r"(bist|nasdaq|nyse|xetra)=[A-Z0-9][A-Z0-9.\-]{0,19}(,[A-Z0-9][A-Z0-9.\-]{0,19}){0,19}"
    r"|binance_futures=[A-Z0-9]{2,20}USDT(,[A-Z0-9]{2,20}USDT){0,9}"
)
BINANCE_SIGNAL_SOURCES = ("etre_file", "alodbe_trend_v1")
V2_DEFAULTS = {
    "bealod_size_quotes_approved": False,
    "quote_feed_markets": [],
    "auto_paper_universe": [],
    "etre_signal_file": None,
}
V3_DEFAULTS = {"binance_signal_source": "etre_file", "bealod_dynamic_watchlist": False}
#: V2.0.025 sources: each is a separate, explicit approval and stays off on upgrade.
V4_DEFAULTS = {"binance_stream_approved": False, "bealod_gecko_approved": False}
V5_DEFAULTS = {
    "bealod_dex_approved": False, "equity_sync_approved": False, "delayed_equity_feeds": [],
}
DELAYED_SOURCE_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,99}")
OPERATOR_FILE = "operator-config.json"
OFFICE_SECRET = "office_read.dpapi"
TOKEN_RE = re.compile(r"[A-Za-z0-9_-]{32,128}")
MINT_RE = re.compile(r"[1-9A-HJ-NP-Za-km-z]{32,44}")


def operator_config(
    *,
    app_port: int,
    binance_observations: bool = False,
    solana_observations: bool = False,
    bealod_auto_scan: bool = False,
    bealod_watchlist: str | list[str] | None = None,
    office_health_port: int | None = None,
    office_ca_file: str | None = None,
    office_read_token: bool = False,
    bealod_size_quotes: bool = False,
    quote_feed_markets: str | list[str] | None = None,
    auto_paper_universe: str | list[str] | None = None,
    etre_signal_file: str | None = None,
    binance_signal_source: str = "etre_file",
    bealod_dynamic_watchlist: bool = False,
    binance_stream: bool = False,
    bealod_gecko: bool = False,
    bealod_dex: bool = False,
    equity_sync: bool = False,
    delayed_equity_feeds: str | list[str] | None = None,
) -> dict:
    """Operator-approved runtime choices. Everything defaults to off.

    Observations are public read-only market data requests (no keys, no orders).
    BEALOD auto-scan additionally needs Solana observations and an explicit watchlist
    of ``mint:pool:quote_mint`` entries. Auto paper sources (BEALOD sized quotes,
    licensed equity feeds, the ETRE signal file) are separate approvals; a worker
    still trades only after an in-app operator activation of a paper account.
    """
    if isinstance(bealod_watchlist, str):
        bealod_watchlist = [m.strip() for m in bealod_watchlist.split(",") if m.strip()]
    watchlist = list(bealod_watchlist or [])
    if len(watchlist) > 10 or len(set(watchlist)) != len(watchlist):
        raise ValueError("BEALOD_WATCHLIST_INVALID")
    for item in watchlist:
        parts = item.split(":")
        if len(parts) != 3 or not all(MINT_RE.fullmatch(p) for p in parts):
            raise ValueError("BEALOD_WATCHLIST_INVALID")
    if len({w.split(":")[0] for w in watchlist}) != len(watchlist):
        raise ValueError("BEALOD_WATCHLIST_INVALID")
    if isinstance(quote_feed_markets, str):
        quote_feed_markets = [m.strip() for m in quote_feed_markets.split(",") if m.strip()]
    feeds = sorted(set(quote_feed_markets or []))
    if not set(feeds) <= set(EQUITY_MARKETS):
        raise ValueError("QUOTE_FEED_MARKET_INVALID")
    if isinstance(delayed_equity_feeds, str):
        delayed_equity_feeds = [b.strip() for b in delayed_equity_feeds.split(";") if b.strip()]
    delayed = list(delayed_equity_feeds or [])
    delayed_markets = set()
    for item in delayed:
        market, _, value = item.partition("=")
        source, _, permission = value.partition(",")
        if (
            market not in EQUITY_MARKETS or market in delayed_markets or market in feeds
            or not DELAYED_SOURCE_RE.fullmatch(source)
            or not permission.strip() or permission != permission.strip() or len(permission) > 200
        ):
            raise ValueError("DELAYED_EQUITY_FEED_INVALID_OR_CONFLICTING")
        delayed_markets.add(market)
    if isinstance(auto_paper_universe, str):
        auto_paper_universe = [u.strip() for u in auto_paper_universe.split(";") if u.strip()]
    universe = list(auto_paper_universe or [])
    if not all(UNIVERSE_RE.fullmatch(u) for u in universe):
        raise ValueError("AUTO_PAPER_UNIVERSE_INVALID")
    if len({u.split("=")[0] for u in universe}) != len(universe):
        raise ValueError("AUTO_PAPER_UNIVERSE_INVALID")
    if bealod_size_quotes and not solana_observations:
        raise ValueError("BEALOD_SIZE_QUOTES_REQUIRE_SOLANA_APPROVAL")
    signal_file = None
    if etre_signal_file:
        signal_path = Path(etre_signal_file)
        if not signal_path.is_absolute():
            raise ValueError("ETRE_SIGNAL_FILE_MUST_BE_ABSOLUTE")
        signal_file = str(signal_path.resolve())
    if binance_signal_source not in BINANCE_SIGNAL_SOURCES:
        raise ValueError("BINANCE_SIGNAL_SOURCE_INVALID")
    if binance_signal_source == "alodbe_trend_v1" and not binance_observations:
        raise ValueError("ALODBE_TREND_V1_REQUIRES_BINANCE_APPROVAL")
    if bealod_dynamic_watchlist and not solana_observations:
        raise ValueError("BEALOD_DYNAMIC_WATCHLIST_REQUIRES_SOLANA_APPROVAL")
    if binance_stream and not binance_observations:
        raise ValueError("BINANCE_STREAM_REQUIRES_BINANCE_APPROVAL")
    if bealod_dex and not bealod_dynamic_watchlist:
        raise ValueError("BEALOD_DEX_REQUIRES_DYNAMIC_WATCHLIST")
    if bealod_gecko and not bealod_dynamic_watchlist:
        raise ValueError("BEALOD_GECKO_REQUIRES_DYNAMIC_WATCHLIST")
    if bealod_auto_scan and not (
        solana_observations and (watchlist or bealod_dynamic_watchlist)
    ):
        raise ValueError("BEALOD_AUTO_SCAN_REQUIRES_SOLANA_APPROVAL_AND_WATCHLIST")
    if watchlist and not solana_observations:
        raise ValueError("BEALOD_WATCHLIST_REQUIRES_SOLANA_APPROVAL")
    office_ca = None
    if office_health_port is not None:
        if not 1024 <= office_health_port <= 65535 or office_health_port == app_port:
            raise ValueError("OFFICE_PORT_INVALID")
        if not office_ca_file:
            raise ValueError("OFFICE_CA_FILE_REQUIRED")
        office_ca = Path(office_ca_file).resolve(strict=True)
        no_reparse(office_ca)
        if not office_ca.is_file() or office_ca.stat().st_size > 256 * 1024:
            raise ValueError("OFFICE_CA_FILE_INVALID")
    elif office_ca_file:
        raise ValueError("OFFICE_PORT_REQUIRED_WITH_CA_FILE")
    return {
        "schema": OPERATOR_SCHEMA,
        "binance_observations_approved": bool(binance_observations),
        "solana_observations_approved": bool(solana_observations),
        "bealod_auto_scan": bool(bealod_auto_scan),
        "bealod_watchlist": watchlist,
        "office_health_port": office_health_port,
        "office_ca_file": str(office_ca) if office_ca else None,
        "office_read_token_configured": bool(office_read_token),
        "bealod_size_quotes_approved": bool(bealod_size_quotes),
        "quote_feed_markets": feeds,
        "auto_paper_universe": universe,
        "etre_signal_file": signal_file,
        "binance_signal_source": binance_signal_source,
        "bealod_dynamic_watchlist": bool(bealod_dynamic_watchlist),
        "binance_stream_approved": bool(binance_stream),
        "bealod_gecko_approved": bool(bealod_gecko),
        "bealod_dex_approved": bool(bealod_dex),
        "equity_sync_approved": bool(equity_sync),
        "delayed_equity_feeds": delayed,
        "real_orders_allowed": False,
    }


def validate_operator(raw: dict, app_port: int) -> dict:
    if raw.get("schema") == LEGACY_OPERATOR_SCHEMA:
        # V2.0.013 file: every new auto-paper source stays off. Its mint-only
        # watchlist never matched the backend's mint:pool:quote format.
        if any(":" not in str(w) for w in raw.get("bealod_watchlist") or []):
            raise ValueError("LEGACY_WATCHLIST_NEEDS_POOL_AND_QUOTE_RECONFIGURE")
        raw = {**V2_DEFAULTS, **raw, "schema": V2_OPERATOR_SCHEMA}
    if raw.get("schema") == V2_OPERATOR_SCHEMA:
        # V2.0.014 file: the V2.0.015 choices (trend source, dynamic watchlist) stay off.
        raw = {**V3_DEFAULTS, **raw, "schema": V3_OPERATOR_SCHEMA}
    if raw.get("schema") == V3_OPERATOR_SCHEMA:
        # V2.0.015..V2.0.023 file: the V2.0.025 sources (stream, GeckoTerminal) stay off.
        raw = {**V4_DEFAULTS, **raw, "schema": V4_OPERATOR_SCHEMA}
    if raw.get("schema") == V4_OPERATOR_SCHEMA:
        raw = {**V5_DEFAULTS, **raw, "schema": OPERATOR_SCHEMA}
    if raw.get("schema") != OPERATOR_SCHEMA or raw.get("real_orders_allowed") is not False:
        raise ValueError("OPERATOR_CONFIG_INVALID")
    checked = operator_config(
        app_port=app_port,
        binance_observations=raw["binance_observations_approved"] is True,
        solana_observations=raw["solana_observations_approved"] is True,
        bealod_auto_scan=raw["bealod_auto_scan"] is True,
        bealod_watchlist=raw["bealod_watchlist"],
        office_health_port=raw["office_health_port"],
        office_ca_file=raw["office_ca_file"],
        office_read_token=raw["office_read_token_configured"] is True,
        bealod_size_quotes=raw["bealod_size_quotes_approved"] is True,
        quote_feed_markets=raw["quote_feed_markets"],
        auto_paper_universe=raw["auto_paper_universe"],
        etre_signal_file=raw["etre_signal_file"],
        binance_signal_source=raw["binance_signal_source"],
        bealod_dynamic_watchlist=raw["bealod_dynamic_watchlist"] is True,
        binance_stream=raw["binance_stream_approved"] is True,
        bealod_gecko=raw["bealod_gecko_approved"] is True,
        bealod_dex=raw["bealod_dex_approved"] is True,
        equity_sync=raw["equity_sync_approved"] is True,
        delayed_equity_feeds=raw["delayed_equity_feeds"],
    )
    if checked != raw:
        raise ValueError("OPERATOR_CONFIG_INVALID")
    return checked


def read_token_from_stdin() -> str:
    """One line from stdin (piped by the PowerShell wrapper); never from argv."""
    value = sys.stdin.readline().strip()
    if not TOKEN_RE.fullmatch(value):
        raise ValueError("OFFICE_READ_TOKEN_FORMAT_INVALID")
    return value


def write_operator(root: Path, config: dict) -> None:
    target = root / OPERATOR_FILE
    temp = root / (OPERATOR_FILE + ".new")
    no_reparse(target)
    no_reparse(temp)
    with temp.open("x", encoding="utf-8") as stream:
        json.dump(config, stream, indent=2)
    os.replace(temp, target)


def require_windows() -> None:
    if sys.platform != "win32" or sys.version_info[:2] != (3, 12):
        raise RuntimeError("WINDOWS_PYTHON_312_REQUIRED")


def no_reparse(path: Path) -> None:
    for candidate in (path, *path.parents):
        try:
            info = candidate.lstat()
        except FileNotFoundError:
            continue
        if candidate.is_symlink() or getattr(info, "st_file_attributes", 0) & (
            stat.FILE_ATTRIBUTE_REPARSE_POINT
        ):
            raise ValueError("REPARSE_PATH_REFUSED")


def sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def verified_manifest(root: Path, expected: str | None = None) -> dict:
    no_reparse(root)
    manifest_path = root / "release-manifest.json"
    no_reparse(manifest_path)
    if manifest_path.stat().st_size > 1024 * 1024:
        raise ValueError("MANIFEST_SIZE_LIMIT")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    commit = manifest["commit"]
    if (
        manifest["schema"] != SCHEMA
        or not re.fullmatch(r"[0-9a-f]{64}", commit)
        or (expected is not None and commit != expected)
        or manifest["real_orders_allowed"] is not False
    ):
        raise ValueError("RELEASE_MANIFEST_MISMATCH")
    files = manifest["files"]
    if not isinstance(files, dict) or not 1 <= len(files) <= 3000:
        raise ValueError("MANIFEST_FILE_LIMIT")
    if len({n.casefold() for n in files}) != len(files):
        raise ValueError("MANIFEST_PATH_COLLISION")
    for name, digest in files.items():
        rel = PurePosixPath(name)
        if (
            not rel.parts
            or rel.is_absolute()
            or rel.as_posix() != name
            or any(
                part in (".", "..")
                or part.endswith((".", " "))
                or any(c in part for c in '\\:*?"<>|')
                for part in rel.parts
            )
            or (
                rel.parts[0] not in ("backend", "frontend", "scripts", "docs")
                and name not in ("README.md", "PROJECT_PLAN.md", "AGENTS.md", ".env.example",
                                 "FINAL_PROGRESS.md")
            )
            or not re.fullmatch(r"[0-9a-f]{64}", digest)
        ):
            raise ValueError("UNSAFE_MANIFEST_PATH_OR_HASH")
        source = root.joinpath(*rel.parts)
        no_reparse(source)
        if not source.is_file() or sha256(source) != digest:
            raise ValueError(f"PACKAGE_FILE_HASH_MISMATCH: {name}")
    for name in (
        "backend/pyproject.toml", "frontend/dist/index.html", "scripts/windows_deploy.py",
        FULL_LOCK, BUILD_LOCK,
    ):
        if name not in files:
            raise ValueError("PACKAGE_REQUIRED_FILE_MISSING")
    return manifest


def check_port(port: int) -> None:
    if not 1024 <= port <= 65535:
        raise ValueError("PORT_OUTSIDE_ALLOWED_RANGE")
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        try:
            sock.bind(("127.0.0.1", port))
        except OSError as exc:
            raise RuntimeError(f"PORT_NOT_AVAILABLE: {port}; existing service preserved") from exc


class Blob(ctypes.Structure):
    _fields_ = [("size", ctypes.c_uint32), ("data", ctypes.POINTER(ctypes.c_ubyte))]


def dpapi(value: bytes, *, protect: bool) -> bytes:
    # Current Windows user only; never pass a token on a command line.
    crypt = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    buffer = (ctypes.c_ubyte * len(value)).from_buffer_copy(value)
    source = Blob(len(value), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_ubyte)))
    result = Blob()
    fn = crypt.CryptProtectData if protect else crypt.CryptUnprotectData
    fn.argtypes = [
        ctypes.POINTER(Blob), ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
        ctypes.c_void_p, ctypes.c_uint32, ctypes.POINTER(Blob),
    ]
    fn.restype = ctypes.c_int
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    kernel.LocalFree.restype = ctypes.c_void_p
    if not fn(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(result)):
        raise OSError("WINDOWS_DPAPI_FAILED")
    try:
        return ctypes.string_at(result.data, result.size)
    finally:
        kernel.LocalFree(result.data)


def child_env() -> dict[str, str]:
    return {
        k: v for k, v in os.environ.items()
        if not k.upper().startswith(("ALODBE_", "PYTHON", "PIP_"))
        and k.upper() not in ("VIRTUAL_ENV", "CONDA_PREFIX")
    }


def run_command(args: list[str], root: Path, *, timeout: int = 1800) -> None:
    env = child_env()
    env.update(PIP_CONFIG_FILE=os.devnull, PIP_NO_INPUT="1", PIP_DISABLE_PIP_VERSION_CHECK="1")
    subprocess.run(args, cwd=root, env=env, check=True, timeout=timeout)


def runtime_env(
    root: Path,
    receipt: dict,
    token: str,
    operator: dict | None = None,
    office_token: str | None = None,
) -> dict[str, str]:
    """Backend environment. ``operator=None`` (install smoke test) keeps every source off."""
    env = child_env()
    approved = operator or {}
    env.update(
        ALODBE_HOST="127.0.0.1",
        ALODBE_PORT=str(receipt["port"]),
        ALODBE_ACCESS_TOKEN=token,
        ALODBE_DATA_DIR=str(root / "var"),
        ALODBE_DB_FILENAME="alodbe.db",
        ALODBE_FRONTEND_DIST=str(root / "frontend" / "dist"),
        ALODBE_LIVE_TRADING="false",
        ALODBE_BINANCE_OBSERVATIONS_APPROVED=str(
            approved.get("binance_observations_approved") is True
        ).lower(),
        ALODBE_SOLANA_OBSERVATIONS_APPROVED=str(
            approved.get("solana_observations_approved") is True
        ).lower(),
        ALODBE_BEALOD_AUTO_SCAN=str(approved.get("bealod_auto_scan") is True).lower(),
        OMP_NUM_THREADS="1",
        OPENBLAS_NUM_THREADS="1",
        MKL_NUM_THREADS="1",
        NUMBA_NUM_THREADS="1",
    )
    if approved.get("bealod_watchlist"):
        env["ALODBE_BEALOD_WATCHLIST"] = ",".join(approved["bealod_watchlist"])
    if approved.get("office_health_port"):
        env["ALODBE_OFFICE_HEALTH_PORT"] = str(approved["office_health_port"])
        env["ALODBE_OFFICE_CA_FILE"] = approved["office_ca_file"]
    if approved.get("office_read_token_configured"):
        if office_token is None or not TOKEN_RE.fullmatch(office_token):
            raise ValueError("OFFICE_READ_TOKEN_MISSING")
        if office_token == token:
            raise ValueError("OFFICE_TOKEN_MUST_DIFFER_FROM_OPERATOR_TOKEN")
        env["ALODBE_OFFICE_READ_TOKEN"] = office_token
    if receipt.get("etre_status_file"):
        env["ALODBE_ETRE_STATUS_FILE"] = receipt["etre_status_file"]
    env["ALODBE_BEALOD_SIZE_QUOTES_APPROVED"] = str(
        approved.get("bealod_size_quotes_approved") is True
    ).lower()
    if approved.get("quote_feed_markets"):
        env["ALODBE_QUOTE_FEED_MARKETS"] = ",".join(approved["quote_feed_markets"])
    if approved.get("auto_paper_universe"):
        env["ALODBE_AUTO_PAPER_UNIVERSE"] = ";".join(approved["auto_paper_universe"])
    if approved.get("etre_signal_file"):
        env["ALODBE_ETRE_SIGNAL_FILE"] = approved["etre_signal_file"]
    env["ALODBE_BINANCE_SIGNAL_SOURCE"] = approved.get("binance_signal_source") or "etre_file"
    env["ALODBE_BEALOD_DYNAMIC_WATCHLIST"] = str(
        approved.get("bealod_dynamic_watchlist") is True
    ).lower()
    env["ALODBE_BINANCE_STREAM_APPROVED"] = str(
        approved.get("binance_stream_approved") is True
    ).lower()
    env["ALODBE_BEALOD_GECKO_APPROVED"] = str(approved.get("bealod_gecko_approved") is True).lower()
    env["ALODBE_BEALOD_DEX_APPROVED"] = str(approved.get("bealod_dex_approved") is True).lower()
    if approved.get("equity_sync_approved") is True:
        env["ALODBE_EQUITY_SYNC_PLAN"] = str(root / "var" / "equity-sync.json")
    if approved.get("delayed_equity_feeds"):
        env["ALODBE_DELAYED_EQUITY_FEEDS"] = ";".join(approved["delayed_equity_feeds"])
    return env


def request(port: int, route: str, token: str | None = None) -> tuple[int, bytes]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
    try:
        headers = {"Authorization": "Bearer " + token} if token else {}
        conn.request("GET", route, headers=headers)
        response = conn.getresponse()
        raw = response.read(4 * 1024 * 1024 + 1)
        if len(raw) > 4 * 1024 * 1024:
            raise ValueError("SMOKE_RESPONSE_LIMIT")
        return response.status, raw
    finally:
        conn.close()


def python_path(root: Path) -> Path:
    return root / ".venv" / "Scripts" / "python.exe"


def smoke_child(existing: bool = False) -> None:
    """Run one private test server in this child; close it gracefully.

    ``existing`` (update): accounts and positions are expected and left untouched.
    """
    import uvicorn

    from alodbe.config import get_settings
    from alodbe.main import create_app

    settings = get_settings()
    root = SOURCE
    if settings.data_dir.resolve() != root / "var" or settings.live_trading_requested:
        raise RuntimeError("SMOKE_UNSAFE_SETTINGS")
    port = settings.port
    token = settings.access_token
    server = uvicorn.Server(
        uvicorn.Config(create_app(settings), host="127.0.0.1", port=port, log_level="warning")
    )
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        sock.bind(("127.0.0.1", port))
        worker = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        worker.start()
        try:
            deadline = time.monotonic() + 60
            while time.monotonic() < deadline and worker.is_alive():
                try:
                    if request(port, "/api/auth/verify", token)[0] == 204:
                        break
                except OSError:
                    pass
                time.sleep(0.5)
            else:
                raise RuntimeError("SMOKE_BACKEND_NOT_READY")
            if request(port, "/api/dashboard")[0] != 401:
                raise RuntimeError("SMOKE_AUTH_BYPASS")
            code, raw = request(port, "/api/health/ready", token)
            ready = json.loads(raw)
            if (
                code != 200
                or ready["status"] != "ready"
                or Path(ready["database"]["path"]).resolve() != root / "var" / "alodbe.db"
            ):
                raise RuntimeError("SMOKE_DATABASE_IDENTITY_MISMATCH")
            code, raw = request(port, "/api/dashboard", token)
            overview = json.loads(raw)
            if (
                code != 200
                or overview["real_orders_allowed"] is not False
                or len(overview["markets"]) != 6
                or (
                    not existing
                    and (overview["portfolio"]["accounts"] or overview["portfolio"]["positions"])
                )
            ):
                raise RuntimeError("SMOKE_PAPER_SAFETY_MISMATCH")
            code, raw = request(port, "/")
            if code != 200 or b"ALODBE" not in raw.upper():
                raise RuntimeError("SMOKE_FRONTEND_MISSING")
        finally:
            server.should_exit = True
            worker.join(20)
            if worker.is_alive():
                raise RuntimeError("SMOKE_BACKEND_SHUTDOWN_FAILED")


def smoke(root: Path, receipt: dict, token: str, log_name: str = "install-smoke.log") -> None:
    check_port(receipt["port"])
    existing = log_name != "install-smoke.log"
    env = runtime_env(root, receipt, token)
    env["ALODBE_AUTO_PAPER_AUTOSTART"] = "false"  # a smoke run never starts a worker
    with (root / log_name).open("xb") as log:
        subprocess.run(
            [str(python_path(root)), "-I", "-B", str(root / "scripts" / "windows_deploy.py"),
             "smoke-child", *(["--existing"] if existing else [])],
            cwd=root,
            env=env,
            stdout=log,
            stderr=subprocess.STDOUT,
            check=True,
            timeout=120,
        )
    check_port(receipt["port"])


def install(args: argparse.Namespace) -> None:
    require_windows()
    manifest = verified_manifest(SOURCE, args.commit)
    root = Path(os.path.abspath(args.root))
    no_reparse(root)
    if root.exists() or not root.parent.is_dir() or root.is_relative_to(SOURCE):
        raise ValueError("FRESH_SEPARATE_INSTALL_DIRECTORY_REQUIRED")
    check_port(args.port)
    legacy = None
    if args.legacy_v131:
        legacy = Path(args.legacy_v131).resolve(strict=True)
        if not legacy.is_file():
            raise ValueError("LEGACY_SOURCE_NOT_FILE")
    etre = None
    if args.etre_status_file:
        etre = Path(args.etre_status_file).resolve(strict=True)
        if not etre.is_file():
            raise ValueError("ETRE_STATUS_NOT_FILE")
    operator = operator_config(
        app_port=args.port,
        binance_observations=args.approve_binance_observations,
        solana_observations=args.approve_solana_observations,
        bealod_auto_scan=args.bealod_auto_scan,
        bealod_watchlist=args.bealod_watchlist,
        office_health_port=args.office_health_port,
        office_ca_file=args.office_ca_file,
        office_read_token=args.office_read_token_stdin,
        bealod_size_quotes=args.approve_bealod_size_quotes,
        quote_feed_markets=args.quote_feed_markets,
        auto_paper_universe=args.auto_paper_universe,
        etre_signal_file=args.etre_signal_file,
        binance_signal_source=args.binance_signal_source,
        bealod_dynamic_watchlist=args.bealod_dynamic_watchlist,
        binance_stream=args.approve_binance_stream,
        bealod_gecko=args.approve_bealod_gecko,
        bealod_dex=args.approve_bealod_dex,
        equity_sync=args.approve_equity_sync,
        delayed_equity_feeds=args.delayed_equity_feeds,
    )
    office_token = read_token_from_stdin() if args.office_read_token_stdin else None
    required = (12 if args.profile == "full" else 2) * GIB
    if legacy:
        wal = Path(str(legacy) + "-wal")
        required += 2 * (legacy.stat().st_size + (wal.stat().st_size if wal.exists() else 0))
    if shutil.disk_usage(root.parent).free < required:
        raise RuntimeError("INSUFFICIENT_FREE_DISK_FOR_FRESH_INSTALL")
    root.mkdir(exist_ok=False)
    print("NEW_INSTALL_ROOT:", root, flush=True)
    try:
        for name in manifest["files"]:
            rel = PurePosixPath(name)
            target = root.joinpath(*rel.parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(SOURCE.joinpath(*rel.parts), target)
        shutil.copyfile(SOURCE / "release-manifest.json", root / "release-manifest.json")
        verified_manifest(root, args.commit)
        (root / "var").mkdir()
        (root / "secrets").mkdir()
        token = secrets.token_urlsafe(48)
        secret_file = root / "secrets" / "operator.dpapi"
        with secret_file.open("xb") as stream:
            stream.write(dpapi(token.encode("ascii"), protect=True))
        if dpapi(secret_file.read_bytes(), protect=False).decode("ascii") != token:
            raise RuntimeError("TOKEN_STORAGE_VERIFICATION_FAILED")
        if office_token is not None:
            if office_token == token:
                raise ValueError("OFFICE_TOKEN_MUST_DIFFER_FROM_OPERATOR_TOKEN")
            office_file = root / "secrets" / OFFICE_SECRET
            with office_file.open("xb") as stream:
                stream.write(dpapi(office_token.encode("ascii"), protect=True))
            if dpapi(office_file.read_bytes(), protect=False).decode("ascii") != office_token:
                raise RuntimeError("OFFICE_TOKEN_STORAGE_VERIFICATION_FAILED")
            office_token = None
        write_operator(root, operator)

        venv.EnvBuilder(with_pip=True, clear=False).create(root / ".venv")
        py = str(python_path(root))
        pip = [py, "-I", "-m", "pip", "install"]
        if args.profile == "full":
            # 1) Hash-pinned build backend; 2) every package of the combined research
            # profile, hash-checked, built without isolation (so the gym sdist build
            # uses only the pinned setuptools); 3) the project, no deps, no isolation.
            run_command(
                pip
                + [
                    "--index-url", "https://pypi.org/simple", "--require-hashes",
                    "--only-binary", ":all:",
                    "-r", str(root.joinpath(*PurePosixPath(BUILD_LOCK).parts)),
                ],
                root,
            )
            run_command(
                pip
                + [
                    "--index-url", "https://pypi.org/simple", "--require-hashes",
                    "--only-binary", ":all:", "--no-binary", "gym", "--no-build-isolation",
                    "-r", str(root.joinpath(*PurePosixPath(FULL_LOCK).parts)),
                ],
                root,
                timeout=3600,
            )
            project = str(root / "backend") + "[" + FULL_EXTRAS + "]"
            run_command(
                pip
                + [
                    "--index-url", "https://pypi.org/simple", "--no-deps",
                    "--no-build-isolation", "-e", project,
                ],
                root,
            )
        else:
            project = str(root / "backend")
            run_command(pip + ["--index-url", "https://pypi.org/simple", "-e", project], root)
        run_command([py, "-I", "-m", "pip", "check"], root)
        if args.profile == "full":
            run_command(
                [
                    py, "-I", "-c",
                    "import lightgbm,river,qlib,torch,gymnasium,stable_baselines3,"
                    "vectorbt,nautilus_trader; assert torch.version.cuda is None",
                ],
                root,
                timeout=180,
            )
        if legacy:
            run_command(
                [py, "-I", "-m", "alodbe.data.snapshot_v131", "--source", str(legacy),
                 "--data-dir", str(root / "var")],
                root,
                timeout=3600,
            )
        receipt = {
            "schema": "alodbe.windows_install.v1",
            "commit": manifest["commit"],
            "profile": args.profile,
            "port": args.port,
            "legacy_snapshot_created": legacy is not None,
            "etre_status_file": str(etre) if etre else None,
            "operator_config": OPERATOR_FILE,
            "real_orders_allowed": False,
            "auto_start": False,
            "state": "READY",
        }
        smoke(root, receipt, token)
        with (root / RUNTIME).open("x", encoding="utf-8") as stream:
            json.dump(receipt, stream, indent=2)
        print("INSTALL_SMOKE_PASS")
        print("OPERATOR_CONFIG:", json.dumps(operator, sort_keys=True))
        print("LOCAL_PANEL:", f"http://127.0.0.1:{args.port}")
        print("START_MANUALLY:", root / "scripts" / "start_windows.ps1")
    except BaseException:
        print("INSTALL_FAILED_NEW_DIRECTORY_PRESERVED:", root, file=sys.stderr)
        raise


def load_install(root: Path = SOURCE) -> tuple[Path, dict, str]:
    require_windows()
    receipt_file = root / RUNTIME
    no_reparse(receipt_file)
    receipt = json.loads(receipt_file.read_text(encoding="utf-8"))
    if (
        receipt["schema"] != "alodbe.windows_install.v1"
        or receipt["state"] != "READY"
        or receipt["real_orders_allowed"] is not False
    ):
        raise ValueError("INSTALL_RECEIPT_NOT_READY")
    verified_manifest(root, receipt["commit"])
    for path in (
        root / "var", root / "var" / "alodbe.db", root / "var" / "alodbe.db-wal",
        root / "var" / "alodbe.db-shm", root / "var" / "history",
        root / "var" / "history" / "v131.sqlite3", python_path(root),
        root / "secrets" / "operator.dpapi",
    ):
        no_reparse(path)
    raw = (root / "secrets" / "operator.dpapi").read_bytes()
    token = dpapi(raw, protect=False).decode("ascii")
    if not TOKEN_RE.fullmatch(token):
        raise ValueError("INSTALL_TOKEN_INVALID")
    return root, receipt, token


def load_operator(root: Path, receipt: dict) -> tuple[dict, str | None]:
    path = root / OPERATOR_FILE
    no_reparse(path)
    if not path.exists():  # installs made before the operator file existed: all off
        return operator_config(app_port=receipt["port"]), None
    operator = validate_operator(json.loads(path.read_text(encoding="utf-8")), receipt["port"])
    office_token = None
    if operator["office_read_token_configured"]:
        secret = root / "secrets" / OFFICE_SECRET
        no_reparse(secret)
        office_token = dpapi(secret.read_bytes(), protect=False).decode("ascii")
    return operator, office_token


def configure(args: argparse.Namespace) -> None:
    """Change operator choices of an existing install while its backend is stopped."""
    root, receipt, token = load_install()
    check_port(receipt["port"])
    operator = operator_config(
        app_port=receipt["port"],
        binance_observations=args.approve_binance_observations,
        solana_observations=args.approve_solana_observations,
        bealod_auto_scan=args.bealod_auto_scan,
        bealod_watchlist=args.bealod_watchlist,
        office_health_port=args.office_health_port,
        office_ca_file=args.office_ca_file,
        office_read_token=args.office_read_token_stdin or args.keep_office_read_token,
        bealod_size_quotes=args.approve_bealod_size_quotes,
        quote_feed_markets=args.quote_feed_markets,
        auto_paper_universe=args.auto_paper_universe,
        etre_signal_file=args.etre_signal_file,
        binance_signal_source=args.binance_signal_source,
        bealod_dynamic_watchlist=args.bealod_dynamic_watchlist,
        binance_stream=args.approve_binance_stream,
        bealod_gecko=args.approve_bealod_gecko,
        bealod_dex=args.approve_bealod_dex,
        equity_sync=args.approve_equity_sync,
        delayed_equity_feeds=args.delayed_equity_feeds,
    )
    secret = root / "secrets" / OFFICE_SECRET
    no_reparse(secret)
    if args.office_read_token_stdin:
        office_token = read_token_from_stdin()
        if office_token == token:
            raise ValueError("OFFICE_TOKEN_MUST_DIFFER_FROM_OPERATOR_TOKEN")
        temp = secret.with_name(OFFICE_SECRET + ".new")
        with temp.open("xb") as stream:
            stream.write(dpapi(office_token.encode("ascii"), protect=True))
        os.replace(temp, secret)
    elif args.keep_office_read_token and not secret.is_file():
        raise ValueError("NO_STORED_OFFICE_READ_TOKEN")
    elif not args.keep_office_read_token and secret.exists():
        secret.unlink()
    write_operator(root, operator)
    print("OPERATOR_CONFIG:", json.dumps(operator, sort_keys=True))


def verify() -> None:
    """Read-only post-install check: files, receipt, secrets, packages, running backend."""
    root, receipt, token = load_install()  # manifest hashes, receipt, DPAPI token
    operator, office_token = load_operator(root, receipt)
    office_token = None
    py = str(python_path(root))
    env = child_env()
    env.update(PYTHONDONTWRITEBYTECODE="1", PIP_NO_INPUT="1", PIP_DISABLE_PIP_VERSION_CHECK="1")
    subprocess.run([py, "-I", "-B", "-m", "pip", "check"], env=env, check=True, timeout=300)
    if receipt["profile"] == "full":
        subprocess.run(
            [py, "-I", "-B", "-c",
             "import lightgbm,river,qlib,torch,gymnasium,stable_baselines3,"
             "vectorbt,nautilus_trader; assert torch.version.cuda is None"],
            env=env, check=True, timeout=300,
        )
    report = {
        "commit": receipt["commit"],
        "profile": receipt["profile"],
        "package_hashes_verified": True,
        "operator_token_dpapi_readable": True,
        "operator_config": operator,
        "real_orders_allowed": False,
    }
    try:
        running = request(receipt["port"], "/api/health")[0] == 200
    except OSError:
        running = False
    report["backend_running"] = running
    if running:
        if request(receipt["port"], "/api/dashboard")[0] != 401:
            raise RuntimeError("VERIFY_AUTH_NOT_ENFORCED")
        code, raw = request(receipt["port"], "/api/health/ready", token)
        ready = json.loads(raw)
        if code != 200 or Path(ready["database"]["path"]).resolve() != root / "var" / "alodbe.db":
            raise RuntimeError("VERIFY_DATABASE_IDENTITY_MISMATCH")
        code, raw = request(receipt["port"], "/api/dashboard", token)
        overview = json.loads(raw)
        if code != 200 or overview["real_orders_allowed"] is not False:
            raise RuntimeError("VERIFY_PAPER_SAFETY_MISMATCH")
        report["backend_ready"] = ready["status"]
        report["markets"] = len(overview["markets"])
        # Read-only auto paper status: a worker state is reported, never changed here.
        code, raw = request(receipt["port"], "/api/auto-paper", token)
        auto = json.loads(raw)
        if code != 200 or auto["real_orders_allowed"] is not False or len(auto["workers"]) != 6:
            raise RuntimeError("VERIFY_AUTO_PAPER_STATUS_INVALID")
        report["auto_paper"] = {
            m: {"state": w["state"], "reason": w.get("reason"), "blocker": auto["blockers"].get(m)}
            for m, w in sorted(auto["workers"].items())
        }
        # Read-only data health (V2.0.015): V131 catalog and candle sync state.
        code, raw = request(receipt["port"], "/api/data/history", token)
        if code == 200:
            history = json.loads(raw)
            if history.get("execution_price_source") is not False:
                raise RuntimeError("VERIFY_HISTORY_USED_AS_EXECUTION_PRICE")
            report["v131_catalog"] = history.get("catalog")
        code, raw = request(receipt["port"], "/api/data/candles/health", token)
        if code == 200:
            report["candle_sync"] = json.loads(raw)
    print(json.dumps(report, indent=2, sort_keys=True))
    print("VERIFY_PASS")


# ---------------------------------------------------------------- in-place update
#: Ledger tables whose rows an update must never change.
LEDGER_TABLES = (
    "paper_accounts", "paper_orders", "paper_fills", "paper_positions", "paper_funding",
    "auto_paper_trades", "auto_paper_workers", "ai_models", "ai_model_promotions",
    "risk_limits", "settings",
)


def database_fingerprint(path: Path) -> dict:
    """Read-only: schema version and a row digest of every application table."""
    conn = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
    try:
        if conn.execute("PRAGMA quick_check").fetchone()[0] != "ok":
            raise RuntimeError(f"DATABASE_INTEGRITY_FAILED: {path.name}")
        names = [
            r[0]
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' "
                "AND name NOT LIKE 'sqlite_%' ORDER BY name"
            )
        ]
        tables = {}
        for name in names:
            digest = hashlib.sha256()
            rows = 0
            quoted = '"' + name.replace('"', '""') + '"'
            cursor = conn.execute(f"SELECT * FROM {quoted} ORDER BY 1")  # noqa: S608
            names_ = [d[0] for d in cursor.description]
            for row in cursor:
                # Column name + value, NULLs left out: a migration that only adds
                # (NULL-filled) columns keeps every existing row's digest.
                pairs = tuple((n, v) for n, v in zip(names_, row, strict=True) if v is not None)
                digest.update(repr(pairs).encode("utf-8"))
                rows += 1
            tables[name] = {"rows": rows, "sha256": digest.hexdigest()}
        version = conn.execute("SELECT max(version) FROM schema_migrations").fetchone()[0]
    finally:
        conn.close()
    return {"schema_version": version, "tables": tables}


def history_identity(path: Path) -> dict | None:
    """Read-only identity of the V131 snapshot: size, mtime and bar count."""
    if not path.exists():
        return None
    no_reparse(path)
    info = path.stat()
    conn = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
    try:
        bars = conn.execute("SELECT count(*) FROM bars").fetchone()[0]
    finally:
        conn.close()
    return {"size": info.st_size, "mtime_ns": info.st_mtime_ns, "bars": bars}


def sqlite_backup(source: Path, target: Path) -> None:
    """Consistent copy through the SQLite backup API, then an integrity check."""
    src = sqlite3.connect(f"file:{source.as_posix()}?mode=ro", uri=True)
    try:
        dst = sqlite3.connect(target)
        try:
            src.backup(dst)
            if dst.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise RuntimeError("BACKUP_INTEGRITY_FAILED")
        finally:
            dst.close()
    finally:
        src.close()


def backup_install(root: Path, files: list[str], stamp: str) -> Path:
    """Copy the code of the running release, its receipt and config, and the database.

    Secrets (DPAPI) and ``var/history`` stay where they are and are not copied.
    """
    target = root / "backups" / stamp
    no_reparse(target)
    target.mkdir(parents=True, exist_ok=False)
    digests = {}
    for name in [*files, "release-manifest.json", RUNTIME, OPERATOR_FILE]:
        source = root.joinpath(*PurePosixPath(name).parts)
        no_reparse(source)
        if not source.is_file():
            if name == OPERATOR_FILE:
                continue
            raise RuntimeError(f"BACKUP_SOURCE_MISSING: {name}")
        dest = target / "code" / Path(*PurePosixPath(name).parts)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, dest)
        digests["code/" + name] = sha256(dest)
    sqlite_backup(root / "var" / "alodbe.db", target / "alodbe.db")
    digests["alodbe.db"] = sha256(target / "alodbe.db")
    with (target / "backup-manifest.json").open("x", encoding="utf-8") as stream:
        json.dump({"schema": "alodbe.update_backup.v1", "files": digests}, stream, indent=2)
    return target


def verify_backup(backup: Path) -> dict:
    manifest = json.loads((backup / "backup-manifest.json").read_text(encoding="utf-8"))
    for name, digest in manifest["files"].items():
        if sha256(backup.joinpath(*PurePosixPath(name).parts)) != digest:
            raise RuntimeError(f"BACKUP_HASH_MISMATCH: {name}")
    return manifest


def replace_code(root: Path, source: Path, old: list[str], new: list[str]) -> None:
    """Remove files only the old release listed, then copy the new release's files."""
    for name in sorted(set(old) - set(new)):
        path = root.joinpath(*PurePosixPath(name).parts)
        no_reparse(path)
        if path.is_file():
            path.unlink()
    for name in new:
        rel = PurePosixPath(name).parts
        target = root.joinpath(*rel)
        no_reparse(target)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source.joinpath(*rel), target)
    shutil.copyfile(source / "release-manifest.json", root / "release-manifest.json")


def restore_install(root: Path, backup: Path, old: list[str], new: list[str], db: bool) -> None:
    """Put the backed-up release (and, if it was touched, the database) back."""
    verify_backup(backup)
    for name in sorted(set(new) - set(old)):
        path = root.joinpath(*PurePosixPath(name).parts)
        if path.is_file():
            path.unlink()
    for name in [*old, "release-manifest.json", RUNTIME, OPERATOR_FILE]:
        saved = backup / "code" / Path(*PurePosixPath(name).parts)
        target = root.joinpath(*PurePosixPath(name).parts)
        if saved.is_file():
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(saved, target)
        elif name == OPERATOR_FILE and target.exists():
            target.unlink()
    if db:
        live = root / "var" / "alodbe.db"
        temp = live.with_name("alodbe.db.restore")
        shutil.copyfile(backup / "alodbe.db", temp)
        for suffix in ("-wal", "-shm"):
            side = Path(str(live) + suffix)
            if side.exists():
                side.unlink()
        os.replace(temp, live)


def check_preserved(before: dict, after: dict, *, migrated: bool) -> None:
    """Every table that existed keeps its rows; after migration only new tables appear."""
    for name, value in before["tables"].items():
        if name == "schema_migrations":
            continue
        if after["tables"].get(name) != value:
            raise RuntimeError(f"UPDATE_CHANGED_EXISTING_TABLE: {name}")
    if not migrated and after["tables"].keys() != before["tables"].keys():
        raise RuntimeError("UPDATE_TABLE_SET_CHANGED")


def check_ledger(before: dict, after: dict) -> None:
    for name in LEDGER_TABLES:
        if name in before["tables"] and (
            after["tables"].get(name, {}).get("rows") != before["tables"][name]["rows"]
        ):
            raise RuntimeError(f"UPDATE_LEDGER_ROW_COUNT_CHANGED: {name}")


def reinstall_project(root: Path, profile: str) -> None:
    """Editable reinstall of the project only; locked dependencies are unchanged."""
    py = str(python_path(root))
    pip = [py, "-I", "-m", "pip", "install", "--index-url", "https://pypi.org/simple"]
    if profile == "full":
        project = str(root / "backend") + "[" + FULL_EXTRAS + "]"
        run_command(pip + ["--no-deps", "--no-build-isolation", "-e", project], root)
    else:
        run_command(pip + ["-e", str(root / "backend")], root)
    run_command([py, "-I", "-m", "pip", "check"], root)


def migrate(root: Path) -> int:
    """Run the new release's migrations on its own database (never on V131)."""
    code = (
        "import sys; from pathlib import Path; "
        "from alodbe.core.db import SCHEMA_VERSION, Database; "
        "Database(Path(sys.argv[1])).initialize(); print(SCHEMA_VERSION)"
    )
    env = child_env()
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    result = subprocess.run(
        [str(python_path(root)), "-I", "-B", "-c", code, str(root / "var" / "alodbe.db")],
        cwd=root, env=env, check=True, timeout=600, capture_output=True, text=True,
    )
    return int(result.stdout.strip().splitlines()[-1])


def require_update_memory() -> None:
    resources = runpy.run_path(str(SOURCE / "backend" / "alodbe" / "core" / "resources.py"))
    sample = resources["probe_memory"]()
    if sample is None:
        raise RuntimeError("UPDATE_MEMORY_MEASUREMENT_UNAVAILABLE")
    if sample.available_bytes < 2 * 1024**3 or sample.available_bytes * 100 < 15 * sample.total_bytes:
        raise RuntimeError("INSUFFICIENT_FREE_MEMORY_FOR_UPDATE")


def update(args: argparse.Namespace) -> None:
    """Update an existing install in place; nothing is reinstalled from scratch."""
    require_windows()
    manifest = verified_manifest(SOURCE, args.commit)
    root = Path(os.path.abspath(args.root))
    no_reparse(root)
    if root == SOURCE or root.is_relative_to(SOURCE) or SOURCE.is_relative_to(root):
        raise ValueError("UPDATE_PACKAGE_MUST_BE_OUTSIDE_INSTALL")
    # Installed source identity: receipt commit and every file hash of its manifest.
    root, receipt, token = load_install(root)
    if receipt["commit"] != args.installed_commit:
        raise ValueError("INSTALLED_COMMIT_MISMATCH")
    if receipt["commit"] == manifest["commit"]:
        raise ValueError("ALREADY_AT_THIS_RELEASE")
    old_manifest = verified_manifest(root, receipt["commit"])
    for lock in (FULL_LOCK, BUILD_LOCK):
        if old_manifest["files"].get(lock) != manifest["files"][lock]:
            raise ValueError("UPDATE_DEPENDENCY_LOCK_CHANGED")
    operator = validate_operator(
        json.loads((root / OPERATOR_FILE).read_text(encoding="utf-8")), receipt["port"]
    ) if (root / OPERATOR_FILE).exists() else operator_config(app_port=receipt["port"])
    check_port(receipt["port"])  # the backend must be stopped
    database = root / "var" / "alodbe.db"
    no_reparse(database)
    needed = 3 * database.stat().st_size + 512 * 1024 * 1024
    if shutil.disk_usage(root).free < needed:
        raise RuntimeError("INSUFFICIENT_FREE_DISK_FOR_UPDATE")
    require_update_memory()
    old_files, new_files = list(old_manifest["files"]), list(manifest["files"])
    history = root / "var" / "history" / "v131.sqlite3"
    history_before = history_identity(history)
    db_before = database_fingerprint(database)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ") + "-" + receipt["commit"][:12]
    backup = backup_install(root, old_files, stamp)
    verify_backup(backup)
    print("UPDATE_BACKUP:", backup, flush=True)
    print("UPDATE_FROM:", receipt["commit"], "TO:", manifest["commit"], flush=True)
    db_touched = False
    try:
        replace_code(root, SOURCE, old_files, new_files)
        verified_manifest(root, manifest["commit"])
        reinstall_project(root, receipt["profile"])
        db_touched = True
        schema = migrate(root)
        db_after = database_fingerprint(database)
        if db_after["schema_version"] != schema:
            raise RuntimeError("UPDATE_SCHEMA_VERSION_MISMATCH")
        check_preserved(db_before, db_after, migrated=True)
        new_receipt = {
            **receipt,
            "commit": manifest["commit"],
            "updated_from": receipt["commit"],
            "update_backup": str(backup),
            "real_orders_allowed": False,
            "auto_start": False,
            "state": "READY",
        }
        temp = root / (RUNTIME + ".new")
        with temp.open("x", encoding="utf-8") as stream:
            json.dump(new_receipt, stream, indent=2)
        os.replace(temp, root / RUNTIME)
        write_operator(root, operator)  # normalized older choices and safe defaults
        smoke(root, new_receipt, token, f"update-smoke-{stamp}.log")
        check_ledger(db_before, database_fingerprint(database))
        if history_identity(history) != history_before:
            raise RuntimeError("UPDATE_CHANGED_V131_HISTORY")
    except BaseException:
        print("UPDATE_FAILED_ROLLING_BACK:", backup, file=sys.stderr, flush=True)
        restore_install(root, backup, old_files, new_files, db_touched)
        reinstall_project(root, receipt["profile"])
        verified_manifest(root, receipt["commit"])
        if database_fingerprint(database)["tables"] != db_before["tables"]:
            print("ROLLBACK_DATABASE_MISMATCH", file=sys.stderr)
        else:
            print("ROLLBACK_COMPLETE:", receipt["commit"], file=sys.stderr)
        raise
    print("UPDATE_SCHEMA_VERSION:", schema)
    print("UPDATE_LEDGER_PRESERVED:", json.dumps(
        {t: db_before["tables"][t]["rows"] for t in LEDGER_TABLES if t in db_before["tables"]},
        sort_keys=True,
    ))
    print("UPDATE_V131_PRESERVED:", json.dumps(history_before, sort_keys=True))
    print("OPERATOR_CONFIG:", json.dumps(operator, sort_keys=True))
    print("AUTO_PAPER_ACTIVATION: explicit, per market, in the panel (nothing was activated)")
    print("UPDATE_PASS")


def manual_backup(args: argparse.Namespace) -> Path:
    """Verified backup of code, receipt, operator config and database (backend stopped)."""
    require_windows()
    root, receipt, _ = load_install(Path(os.path.abspath(args.root)))
    check_port(receipt["port"])
    manifest = verified_manifest(root, receipt["commit"])
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ") + "-manual-" + receipt["commit"][:12]
    backup = backup_install(root, list(manifest["files"]), stamp)
    verify_backup(backup)
    print("BACKUP:", backup)
    print("BACKUP_PASS")
    return backup


def rollback(args: argparse.Namespace) -> None:
    """Return to the release saved in an update backup. Nothing is deleted.

    The current state is backed up first. The database is replaced by the backed-up one
    only with ``--restore-database`` (paper activity after that backup then lives only
    in the safety backup); without it the rollback refuses a database the older
    release cannot open.
    """
    require_windows()
    root, receipt, _ = load_install(Path(os.path.abspath(args.root)))
    check_port(receipt["port"])
    name = args.backup
    if not re.fullmatch(r"[0-9]{8}T[0-9]{6}Z-[0-9a-z-]{1,40}", name):
        raise ValueError("ROLLBACK_BACKUP_NAME_INVALID")
    backup = root / "backups" / name
    no_reparse(backup)
    verify_backup(backup)
    target = verified_manifest(backup / "code", None)
    if target["commit"] == receipt["commit"]:
        raise ValueError("ROLLBACK_TARGET_IS_CURRENT_RELEASE")
    current = verified_manifest(root, receipt["commit"])
    for lock in (FULL_LOCK, BUILD_LOCK):
        if target["files"].get(lock) != current["files"][lock]:
            raise ValueError("ROLLBACK_DEPENDENCY_LOCK_DIFFERS")
    database = root / "var" / "alodbe.db"
    saved_schema = database_fingerprint(backup / "alodbe.db")["schema_version"]
    live_schema = database_fingerprint(database)["schema_version"]
    if live_schema > saved_schema and not args.restore_database:
        raise ValueError("ROLLBACK_REQUIRES_DATABASE_RESTORE_FLAG")
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ") + "-pre-rollback-" + receipt["commit"][:12]
    safety = backup_install(root, list(current["files"]), stamp)
    verify_backup(safety)
    print("ROLLBACK_SAFETY_BACKUP:", safety, flush=True)
    history = root / "var" / "history" / "v131.sqlite3"
    history_before = history_identity(history)
    restore_install(
        root, backup, list(target["files"]), list(current["files"]), args.restore_database
    )
    reinstall_project(root, receipt["profile"])
    verified_manifest(root, target["commit"])
    if history_identity(history) != history_before:
        raise RuntimeError("ROLLBACK_CHANGED_V131_HISTORY")
    print("ROLLBACK_TO:", target["commit"])
    print("ROLLBACK_DATABASE_RESTORED:", bool(args.restore_database))
    print("ROLLBACK_PASS")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    setup = commands.add_parser("install")
    setup.add_argument("--root", required=True)
    setup.add_argument("--commit", required=True)
    setup.add_argument("--port", type=int, default=8710)
    setup.add_argument("--profile", choices=["core", "full"], default="full")
    setup.add_argument("--legacy-v131")
    setup.add_argument("--etre-status-file")
    change = commands.add_parser("configure")
    for parser_ in (setup, change):
        parser_.add_argument("--approve-binance-observations", action="store_true")
        parser_.add_argument("--approve-solana-observations", action="store_true")
        parser_.add_argument("--bealod-auto-scan", action="store_true")
        parser_.add_argument("--bealod-watchlist", default="")
        parser_.add_argument("--office-health-port", type=int)
        parser_.add_argument("--office-ca-file")
        parser_.add_argument("--office-read-token-stdin", action="store_true")
        parser_.add_argument("--approve-bealod-size-quotes", action="store_true")
        parser_.add_argument("--quote-feed-markets", default="")
        parser_.add_argument("--auto-paper-universe", default="")
        parser_.add_argument("--etre-signal-file")
        parser_.add_argument(
            "--binance-signal-source", choices=BINANCE_SIGNAL_SOURCES, default="etre_file"
        )
        parser_.add_argument("--bealod-dynamic-watchlist", action="store_true")
        parser_.add_argument("--approve-binance-stream", action="store_true")
        parser_.add_argument("--approve-bealod-gecko", action="store_true")
        parser_.add_argument("--approve-bealod-dex", action="store_true")
        parser_.add_argument("--approve-equity-sync", action="store_true")
        parser_.add_argument("--delayed-equity-feeds", default="")
    change.add_argument("--keep-office-read-token", action="store_true")
    commands.add_parser("start")
    commands.add_parser("verify")
    commands.add_parser("show-token")
    child = commands.add_parser("smoke-child")
    child.add_argument("--existing", action="store_true")
    upgrade = commands.add_parser("update")
    upgrade.add_argument("--root", required=True)
    upgrade.add_argument("--commit", required=True)
    upgrade.add_argument("--installed-commit", required=True)
    save = commands.add_parser("backup")
    save.add_argument("--root", required=True)
    back = commands.add_parser("rollback")
    back.add_argument("--root", required=True)
    back.add_argument("--backup", required=True)
    back.add_argument("--restore-database", action="store_true")
    args = parser.parse_args()
    if args.command == "install":
        install(args)
        return
    if args.command == "configure":
        configure(args)
        return
    if args.command == "verify":
        verify()
        return
    if args.command == "update":
        update(args)
        return
    if args.command == "backup":
        manual_backup(args)
        return
    if args.command == "rollback":
        rollback(args)
        return
    if args.command == "smoke-child":
        require_windows()
        smoke_child(args.existing)
        return
    root, receipt, token = load_install()
    if args.command == "show-token":
        print(token)
        return
    check_port(receipt["port"])
    print("PAPER_ONLY_LOCAL_PANEL:", f"http://127.0.0.1:{receipt['port']}", flush=True)
    operator, office_token = load_operator(root, receipt)
    print("OPERATOR_CONFIG:", json.dumps(operator, sort_keys=True), flush=True)
    # Run in the installed interpreter, not in a nested venv launcher.
    env = runtime_env(root, receipt, token, operator, office_token)
    os.environ.clear()
    os.environ.update(env)
    from alodbe.__main__ import main as run_backend

    run_backend()


if __name__ == "__main__":
    main()
