"""Platform-independent parts of the Windows installer (Windows-only parts run in CI)."""

import importlib.util
import json
import re
from pathlib import Path

import pytest

from alodbe.config import REPO_ROOT

SCRIPT = REPO_ROOT / "scripts" / "windows_deploy.py"
LOCK = REPO_ROOT / "backend" / "requirements" / "windows-py312-full.lock"
MINT = "So11111111111111111111111111111111111111112"
POOL = "58oQChx4yWmvKdwLLZzBi4ChoCc2fqCUWBkwMihLYQo2"
USDC = "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"
WATCH = f"{MINT}:{POOL}:{USDC}"
TOKEN = "a" * 48
OFFICE = "b" * 48


@pytest.fixture(scope="module")
def deploy():
    spec = importlib.util.spec_from_file_location("windows_deploy_under_test", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _receipt():
    return {"port": 8710, "etre_status_file": None}


def test_default_operator_config_keeps_every_source_off(deploy, tmp_path):
    config = deploy.operator_config(app_port=8710)
    env = deploy.runtime_env(tmp_path, _receipt(), TOKEN, config)
    assert env["ALODBE_BINANCE_OBSERVATIONS_APPROVED"] == "false"
    assert env["ALODBE_SOLANA_OBSERVATIONS_APPROVED"] == "false"
    assert env["ALODBE_BEALOD_AUTO_SCAN"] == "false"
    assert env["ALODBE_LIVE_TRADING"] == "false"
    assert "ALODBE_OFFICE_HEALTH_PORT" not in env
    assert "ALODBE_OFFICE_READ_TOKEN" not in env
    assert config["real_orders_allowed"] is False


def test_install_smoke_environment_ignores_operator_choices(deploy, tmp_path):
    env = deploy.runtime_env(tmp_path, _receipt(), TOKEN, None)
    assert env["ALODBE_SOLANA_OBSERVATIONS_APPROVED"] == "false"
    assert "ALODBE_BEALOD_WATCHLIST" not in env


def test_operator_approved_sources_and_office_reach_the_backend(deploy, tmp_path, monkeypatch):
    ca = tmp_path / "office-ca.pem"
    ca.write_text("fixture certificate placeholder", encoding="ascii")
    monkeypatch.setenv("ALODBE_LIVE_TRADING", "true")  # inherited values never pass through
    config = deploy.operator_config(
        app_port=8710,
        binance_observations=True,
        solana_observations=True,
        bealod_auto_scan=True,
        bealod_watchlist=WATCH,
        office_health_port=8443,
        office_ca_file=str(ca),
        office_read_token=True,
    )
    env = deploy.runtime_env(tmp_path, _receipt(), TOKEN, config, OFFICE)
    assert env["ALODBE_BINANCE_OBSERVATIONS_APPROVED"] == "true"
    assert env["ALODBE_SOLANA_OBSERVATIONS_APPROVED"] == "true"
    assert env["ALODBE_BEALOD_AUTO_SCAN"] == "true"
    assert env["ALODBE_BEALOD_WATCHLIST"] == WATCH
    assert env["ALODBE_OFFICE_HEALTH_PORT"] == "8443"
    assert Path(env["ALODBE_OFFICE_CA_FILE"]) == ca.resolve()
    assert env["ALODBE_OFFICE_READ_TOKEN"] == OFFICE
    assert env["ALODBE_LIVE_TRADING"] == "false"
    # The stored file holds no secret value, only that one is configured.
    assert OFFICE not in json.dumps(config)
    assert deploy.validate_operator(json.loads(json.dumps(config)), 8710) == config


@pytest.mark.parametrize(
    ("kwargs", "error"),
    [
        ({"bealod_auto_scan": True}, "BEALOD_AUTO_SCAN_REQUIRES"),
        (
            {"bealod_auto_scan": True, "solana_observations": True},
            "BEALOD_AUTO_SCAN_REQUIRES",
        ),
        ({"bealod_watchlist": WATCH}, "BEALOD_WATCHLIST_REQUIRES_SOLANA"),
        ({"solana_observations": True, "bealod_watchlist": "not-a-mint"}, "WATCHLIST_INVALID"),
        ({"solana_observations": True, "bealod_watchlist": MINT}, "WATCHLIST_INVALID"),
        ({"solana_observations": True, "bealod_watchlist": f"{WATCH},{WATCH}"}, "INVALID"),
        ({"bealod_size_quotes": True}, "SIZE_QUOTES_REQUIRE_SOLANA"),
        ({"quote_feed_markets": "bist,binance"}, "QUOTE_FEED_MARKET_INVALID"),
        ({"auto_paper_universe": "bist=thyao"}, "AUTO_PAPER_UNIVERSE_INVALID"),
        ({"auto_paper_universe": "bist=THYAO;bist=ASELS"}, "AUTO_PAPER_UNIVERSE_INVALID"),
        ({"auto_paper_universe": "bealod=X"}, "AUTO_PAPER_UNIVERSE_INVALID"),
        ({"etre_signal_file": "relative/signal.json"}, "MUST_BE_ABSOLUTE"),
        ({"office_health_port": 8710, "office_ca_file": "x"}, "OFFICE_PORT_INVALID"),
        ({"office_health_port": 8443}, "OFFICE_CA_FILE_REQUIRED"),
        ({"office_ca_file": "x"}, "OFFICE_PORT_REQUIRED"),
    ],
)
def test_invalid_operator_choices_refused(deploy, kwargs, error):
    with pytest.raises(ValueError, match=error):
        deploy.operator_config(app_port=8710, **kwargs)


def test_office_token_rules(deploy, tmp_path):
    config = deploy.operator_config(app_port=8710, office_read_token=True)
    with pytest.raises(ValueError, match="OFFICE_READ_TOKEN_MISSING"):
        deploy.runtime_env(tmp_path, _receipt(), TOKEN, config, None)
    with pytest.raises(ValueError, match="MUST_DIFFER"):
        deploy.runtime_env(tmp_path, _receipt(), TOKEN, config, TOKEN)


def test_tampered_operator_file_refused(deploy):
    config = deploy.operator_config(app_port=8710)
    for change in ({"real_orders_allowed": True}, {"schema": "other"}, {"extra": 1}):
        with pytest.raises((ValueError, KeyError)):
            deploy.validate_operator({**config, **change}, 8710)


def test_full_profile_lock_is_exact_hashed_and_cpu_torch(deploy):
    assert deploy.FULL_LOCK == LOCK.relative_to(REPO_ROOT).as_posix()
    text = LOCK.read_text(encoding="utf-8")
    pins = dict(re.findall(r"^([a-z0-9][a-z0-9._-]*)==([^ \\\n]+) \\$", text, re.MULTILINE))
    assert len(pins) >= 200
    for name in (
        "lightgbm",
        "river",
        "pyqlib",
        "torch",
        "gymnasium",
        "stable-baselines3",
        "vectorbt",
        "nautilus-trader",
        "fastapi",
    ):
        assert name in pins, name
    assert pins["torch"] == "2.10.0"
    assert pins["vectorbt"] == "0.28.1" and pins["nautilus-trader"] == "1.221.0"
    blocks = re.split(r"\n(?=[a-z0-9][a-z0-9._-]*==)", text.split("\n", 7)[-1])
    assert all("--hash=sha256:" in block for block in blocks if "==" in block)


def test_build_backend_is_hash_pinned_and_isolation_disabled(deploy):
    build = REPO_ROOT / "backend" / "requirements" / "windows-py312-build.lock"
    assert deploy.BUILD_LOCK == build.relative_to(REPO_ROOT).as_posix()
    text = build.read_text(encoding="utf-8")
    pins = dict(re.findall(r"^([a-z0-9][a-z0-9._-]*)==([^ \\\n]+) \\$", text, re.MULTILINE))
    full = dict(
        re.findall(r"^([a-z0-9][a-z0-9._-]*)==([^ \\\n]+) \\$", LOCK.read_text(), re.MULTILINE)
    )
    assert pins == {"setuptools": full["setuptools"]}  # same pin as the full profile
    assert text.count("--hash=sha256:") == 2
    source = (REPO_ROOT / "scripts" / "windows_deploy.py").read_text(encoding="utf-8")
    # The gym sdist, the editable project (install) and the editable project
    # reinstall (update) build only against the pinned backend.
    assert source.count('"--no-build-isolation"') == 3
    assert source.index("BUILD_LOCK).parts") < source.index("FULL_LOCK).parts")


def test_auto_paper_sources_reach_the_backend(deploy, tmp_path):
    signal = tmp_path / "etre-signal.json"
    config = deploy.operator_config(
        app_port=8710,
        solana_observations=True,
        bealod_size_quotes=True,
        quote_feed_markets="xetra,bist",
        auto_paper_universe="bist=THYAO,ASELS;nasdaq=AAPL",
        etre_signal_file=str(signal),
    )
    env = deploy.runtime_env(tmp_path, _receipt(), TOKEN, config)
    assert env["ALODBE_BEALOD_SIZE_QUOTES_APPROVED"] == "true"
    assert env["ALODBE_QUOTE_FEED_MARKETS"] == "bist,xetra"
    assert env["ALODBE_AUTO_PAPER_UNIVERSE"] == "bist=THYAO,ASELS;nasdaq=AAPL"
    assert Path(env["ALODBE_ETRE_SIGNAL_FILE"]) == signal.resolve()
    assert env["ALODBE_LIVE_TRADING"] == "false"
    assert deploy.validate_operator(json.loads(json.dumps(config)), 8710) == config


def test_default_config_exports_no_auto_paper_source(deploy, tmp_path):
    env = deploy.runtime_env(tmp_path, _receipt(), TOKEN, deploy.operator_config(app_port=8710))
    assert env["ALODBE_BEALOD_SIZE_QUOTES_APPROVED"] == "false"
    for name in ("QUOTE_FEED_MARKETS", "AUTO_PAPER_UNIVERSE", "ETRE_SIGNAL_FILE"):
        assert f"ALODBE_{name}" not in env


def test_legacy_v1_operator_file_upgrades_with_sources_off(deploy):
    legacy = {
        "schema": "alodbe.operator_config.v1",
        "binance_observations_approved": True,
        "solana_observations_approved": False,
        "bealod_auto_scan": False,
        "bealod_watchlist": [],
        "office_health_port": None,
        "office_ca_file": None,
        "office_read_token_configured": False,
        "real_orders_allowed": False,
    }
    upgraded = deploy.validate_operator(legacy, 8710)
    assert upgraded["schema"] == "alodbe.operator_config.v5"
    assert upgraded["binance_signal_source"] == "etre_file"
    assert upgraded["bealod_dynamic_watchlist"] is False
    assert upgraded["bealod_size_quotes_approved"] is False
    assert upgraded["quote_feed_markets"] == []
    assert upgraded["etre_signal_file"] is None
    mint_only = {**legacy, "solana_observations_approved": True, "bealod_watchlist": [MINT]}
    with pytest.raises(ValueError, match="RECONFIGURE"):
        deploy.validate_operator(mint_only, 8710)
    with pytest.raises(ValueError, match="OPERATOR_CONFIG_INVALID"):
        deploy.validate_operator({**legacy, "real_orders_allowed": True}, 8710)


def test_v2_operator_file_upgrades_with_v2015_choices_off(deploy):
    v2 = {
        "schema": "alodbe.operator_config.v2",
        "binance_observations_approved": True,
        "solana_observations_approved": True,
        "bealod_auto_scan": False,
        "bealod_watchlist": [WATCH],
        "office_health_port": None,
        "office_ca_file": None,
        "office_read_token_configured": False,
        "bealod_size_quotes_approved": True,
        "quote_feed_markets": [],
        "auto_paper_universe": ["nasdaq=AAPL"],
        "etre_signal_file": None,
        "real_orders_allowed": False,
    }
    upgraded = deploy.validate_operator(v2, 8710)
    assert upgraded["schema"] == "alodbe.operator_config.v5"
    assert upgraded["binance_signal_source"] == "etre_file"
    assert upgraded["bealod_dynamic_watchlist"] is False
    assert upgraded["bealod_watchlist"] == [WATCH]
    assert upgraded["auto_paper_universe"] == ["nasdaq=AAPL"]


def test_v2015_choices_reach_the_backend_only_with_their_approvals(deploy, tmp_path):
    config = deploy.operator_config(
        app_port=8710,
        binance_observations=True,
        solana_observations=True,
        bealod_auto_scan=True,
        bealod_dynamic_watchlist=True,
        binance_signal_source="alodbe_trend_v1",
        auto_paper_universe="binance_futures=BTCUSDT,ETHUSDT;xetra=SAP",
    )
    env = deploy.runtime_env(tmp_path, _receipt(), TOKEN, config)
    assert env["ALODBE_BINANCE_SIGNAL_SOURCE"] == "alodbe_trend_v1"
    assert env["ALODBE_BEALOD_DYNAMIC_WATCHLIST"] == "true"
    assert env["ALODBE_AUTO_PAPER_UNIVERSE"] == "binance_futures=BTCUSDT,ETHUSDT;xetra=SAP"
    assert env["ALODBE_LIVE_TRADING"] == "false"
    assert deploy.validate_operator(json.loads(json.dumps(config)), 8710) == config
    default = deploy.runtime_env(tmp_path, _receipt(), TOKEN, None)
    assert default["ALODBE_BINANCE_SIGNAL_SOURCE"] == "etre_file"
    assert default["ALODBE_BEALOD_DYNAMIC_WATCHLIST"] == "false"
    for kwargs, error in (
        ({"binance_signal_source": "alodbe_trend_v1"}, "REQUIRES_BINANCE_APPROVAL"),
        ({"binance_signal_source": "etre_original"}, "BINANCE_SIGNAL_SOURCE_INVALID"),
        ({"bealod_dynamic_watchlist": True}, "REQUIRES_SOLANA_APPROVAL"),
        ({"auto_paper_universe": "binance_futures=BTCUSD"}, "AUTO_PAPER_UNIVERSE_INVALID"),
        (
            {"auto_paper_universe": "binance_futures=" + ",".join(f"A{i}USDT" for i in range(11))},
            "AUTO_PAPER_UNIVERSE_INVALID",
        ),
    ):
        with pytest.raises(ValueError, match=error):
            deploy.operator_config(app_port=8710, **kwargs)


def test_vps_preflight_is_read_only():
    text = (REPO_ROOT / "scripts" / "vps_preflight.ps1").read_text(encoding="utf-8")
    code = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))
    forbidden = re.compile(
        r"\b(Set-|Stop-|Remove-|New-Item|New-Service|Out-File|Add-Content|Start-Process|"
        r"Restart-|Rename-|Move-Item|Copy-Item|Install-|Uninstall-|Register-|Unregister-|"
        r"Enable-|Disable-|Invoke-WebRequest|Invoke-RestMethod|sc\.exe|netsh|icacls|reg\s+add)",
        re.IGNORECASE,
    )
    assert not forbidden.findall(code)
    assert "PREFLIGHT_PASS" in text and "PREFLIGHT_FAIL" in text


def test_operator_v5_exports_equity_feeds_and_independent_dex_approval(deploy, tmp_path):
    config = deploy.operator_config(
        app_port=8710,
        quote_feed_markets="bist",
        solana_observations=True,
        bealod_dynamic_watchlist=True,
        bealod_dex=True,
        equity_sync=True,
        delayed_equity_feeds="nasdaq=licensed-vendor,agreement",
    )
    assert deploy.validate_operator(config, 8710) == config
    env = deploy.runtime_env(tmp_path, _receipt(), TOKEN, config)
    assert env["ALODBE_BEALOD_DEX_APPROVED"] == "true"
    assert env["ALODBE_BEALOD_GECKO_APPROVED"] == "false"
    assert env["ALODBE_EQUITY_SYNC_PLAN"] == str(tmp_path / "var" / "equity-sync.json")
    assert env["ALODBE_DELAYED_EQUITY_FEEDS"] == "nasdaq=licensed-vendor,agreement"
    with pytest.raises(ValueError, match="DELAYED_EQUITY_FEED_INVALID_OR_CONFLICTING"):
        deploy.operator_config(
            app_port=8710,
            quote_feed_markets="bist",
            delayed_equity_feeds="bist=licensed-vendor,agreement",
        )
    v4 = {key: value for key, value in config.items() if key not in deploy.V5_DEFAULTS}
    v4["schema"] = "alodbe.operator_config.v4"
    upgraded = deploy.validate_operator(v4, 8710)
    assert {key: upgraded[key] for key in deploy.V5_DEFAULTS} == deploy.V5_DEFAULTS


def test_update_memory_preflight_fails_closed(deploy, monkeypatch):
    from alodbe.core.resources import MemorySample

    gib = 1024**3
    for sample, expected in (
        (None, "UPDATE_MEMORY_MEASUREMENT_UNAVAILABLE"),
        (MemorySample(20 * gib, 2 * gib), "INSUFFICIENT_FREE_MEMORY_FOR_UPDATE"),
    ):
        monkeypatch.setattr(
            deploy.runpy, "run_path", lambda _, value=sample: {"probe_memory": lambda: value}
        )
        with pytest.raises(RuntimeError, match=expected):
            deploy.require_update_memory()
    monkeypatch.setattr(
        deploy.runpy,
        "run_path",
        lambda _: {"probe_memory": lambda: MemorySample(20 * gib, 4 * gib)},
    )
    deploy.require_update_memory()
