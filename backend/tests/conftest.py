from __future__ import annotations

import secrets
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from alodbe.config import Settings
from alodbe.core import resources
from alodbe.core.clock import FixedClock
from alodbe.main import create_app
from alodbe.services import Services, build_services

# Tuesday 2026-12-15 15:00 UTC: BIST, XETRA, NASDAQ and NYSE regular sessions all open.
ALL_OPEN = datetime(2026, 12, 15, 15, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def deterministic_research_memory(monkeypatch):
    # Admission policy tests use explicit samples, not the CI machine's changing free RAM.
    # The real OS measurement has its own smoke test.
    monkeypatch.setattr(
        resources, "probe_memory", lambda: resources.MemorySample(20 * 1024**3, 10 * 1024**3)
    )


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(
        data_dir=tmp_path / "var",
        frontend_dist=tmp_path / "no-dist",
        access_token=secrets.token_urlsafe(32),
    )


@pytest.fixture
def clock() -> FixedClock:
    return FixedClock(ALL_OPEN)


@pytest.fixture
def services(settings: Settings, clock: FixedClock) -> Iterator[Services]:
    svc = build_services(settings, clock=clock)
    yield svc
    svc.close()


@pytest.fixture
def client(services: Services) -> Iterator[TestClient]:
    headers = {"Authorization": f"Bearer {services.settings.access_token}"}
    with TestClient(create_app(services=services), headers=headers) as c:
        yield c
