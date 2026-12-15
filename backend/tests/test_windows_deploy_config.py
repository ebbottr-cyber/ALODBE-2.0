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
        bealod_watchlist=MINT,
        office_health_port=8443,
        office_ca_file=str(ca),
        office_read_token=True,
    )
    env = deploy.runtime_env(tmp_path, _receipt(), TOKEN, config, OFFICE)
    assert env["ALODBE_BINANCE_OBSERVATIONS_APPROVED"] == "true"
    assert env["ALODBE_SOLANA_OBSERVATIONS_APPROVED"] == "true"
    assert env["ALODBE_BEALOD_AUTO_SCAN"] == "true"
    assert env["ALODBE_BEALOD_WATCHLIST"] == MINT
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
        ({"bealod_watchlist": MINT}, "BEALOD_WATCHLIST_REQUIRES_SOLANA"),
        ({"solana_observations": True, "bealod_watchlist": "not-a-mint"}, "WATCHLIST_INVALID"),
        ({"solana_observations": True, "bealod_watchlist": f"{MINT},{MINT}"}, "INVALID"),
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
