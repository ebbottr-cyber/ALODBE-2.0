from statistics import fmean
from threading import Event

import pytest

from alodbe.ai.contracts import (
    AIIntegration,
    Capability,
    IntegrationDescriptor,
    IntegrationStatus,
    IntegrationUnavailableError,
    TrainingResult,
)
from alodbe.ai.registry import IntegrationRegistry
from alodbe.core.resources import ResearchBlocked
from alodbe.services import build_services

EXPECTED = {"lightgbm", "river", "qlib", "pytorch", "rl", "vectorbt", "nautilus"}


def test_catalog_contains_seven_and_only_implemented_adapters_can_be_ready(services):
    items = services.integrations.all()
    assert {i.descriptor.id for i in items} == EXPECTED
    with pytest.raises(KeyError):
        services.integrations.get("freqai")
    for i in items:
        assert i.adapter_implemented is True
        expected = IntegrationStatus.NOT_INSTALLED
        if i.package_installed():
            expected = (
                IntegrationStatus.READY
                if i.adapter_implemented
                else IntegrationStatus.INSTALLED_ADAPTER_PENDING
            )
        assert i.status() is expected
        if i.adapter_implemented:
            expected_capability = (
                Capability.BACKTEST
                if i.descriptor.id in ("vectorbt", "nautilus")
                else Capability.TRAIN
            )
            assert i.descriptor.capabilities == (expected_capability,)


def test_training_refused_for_unavailable_integration(services):
    m = services.models.register("vectorbt-bist", "vectorbt", "bist", {})
    with pytest.raises(IntegrationUnavailableError):
        services.training.submit(
            m["id"], {"adapter_id": "csv", "symbol": "X", "timeframe": "1d"}, run_inline=True
        )
    assert services.training.list_jobs() == []
    assert services.models.get(m["id"])["metrics"] is None


def test_model_versions_increment(services):
    a = services.models.register("m", "river", None, {"a": 1})
    b = services.models.register("m", "river", None, {"a": 2})
    assert (a["version"], b["version"]) == (1, 2)
    with pytest.raises(KeyError):
        services.models.register("m", "does-not-exist", None, {})


class _MeanCloseIntegration(AIIntegration):
    """Test-only integration: 'trains' by computing the mean close of the real CSV rows."""

    descriptor = IntegrationDescriptor(
        id="test-mean",
        name="Test mean",
        role="test",
        python_modules=("json",),
        install_hint="",
        capabilities=(Capability.TRAIN,),
        license="n/a",
    )
    adapter_implemented = True

    def train(self, params, dataset):
        if params.get("fail"):
            raise RuntimeError("requested failure")
        closes = [float(c.close) for c in dataset.candles]
        return TrainingResult(metrics={"rows": len(closes), "mean_close": fmean(closes)})


def test_training_pipeline_end_to_end_with_test_integration(settings, clock):
    csv_dir = settings.data_dir / "csv" / "nasdaq"
    csv_dir.mkdir(parents=True)
    (csv_dir / "AAPL_1d.csv").write_text(
        "open_time,open,high,low,close,volume\n"
        "2026-01-01T00:00:00Z,1,3,1,2,10\n"
        "2026-01-02T00:00:00Z,2,5,2,4,10\n"
    )
    svc = build_services(
        settings, clock=clock, integrations=IntegrationRegistry([_MeanCloseIntegration()])
    )
    try:
        m = svc.models.register("mean", "test-mean", "nasdaq", {})
        job = svc.training.submit(
            m["id"],
            {"adapter_id": "csv_nasdaq", "symbol": "AAPL", "timeframe": "1d"},
            run_inline=True,
        )
        job = svc.training.get_job(job["id"])
        assert job["status"] == "succeeded"
        assert job["metrics"] == {"rows": 2, "mean_close": 3.0}
        assert svc.models.get(m["id"])["status"] == "trained"

        with pytest.raises(ValueError, match="dataset_market_mismatch"):
            svc.training.submit(
                m["id"],
                {"adapter_id": "v131_nyse", "symbol": "AAPL", "timeframe": "1d"},
                run_inline=True,
            )

        bad = svc.models.register("mean-fail", "test-mean", "nasdaq", {"fail": True})
        job = svc.training.submit(
            bad["id"],
            {"adapter_id": "csv_nasdaq", "symbol": "AAPL", "timeframe": "1d"},
            run_inline=True,
        )
        job = svc.training.get_job(job["id"])
        assert job["status"] == "failed" and "requested failure" in job["error"]
        assert svc.models.get(bad["id"])["status"] == "failed"
        assert svc.models.get(bad["id"])["metrics"] is None

        missing = svc.training.submit(
            m["id"],
            {"adapter_id": "csv_nasdaq", "symbol": "MSFT", "timeframe": "1d"},
            run_inline=True,
        )
        assert svc.training.get_job(missing["id"])["status"] == "failed"
    finally:
        svc.close()


def test_background_training_executor(settings, clock):
    csv_dir = settings.data_dir / "csv"
    csv_dir.mkdir(parents=True)
    (csv_dir / "A_1h.csv").write_text(
        "open_time,open,high,low,close,volume\n2026-01-01T00:00:00Z,1,1,1,1,1\n"
    )
    svc = build_services(
        settings, clock=clock, integrations=IntegrationRegistry([_MeanCloseIntegration()])
    )
    m = svc.models.register("bg", "test-mean", None, {})
    job = svc.training.submit(m["id"], {"adapter_id": "csv", "symbol": "A", "timeframe": "1h"})
    svc.close()  # waits for the worker
    assert svc.training.get_job(job["id"])["status"] == "succeeded"


def test_training_records_quality_and_rejects_gaps(settings, clock):
    csv_dir = settings.data_dir / "csv" / "nasdaq"
    csv_dir.mkdir(parents=True)
    (csv_dir / "ABC_5m.csv").write_text(
        "open_time,open,high,low,close,volume\n"
        "2026-01-05T15:00:00Z,1,1,1,1,1\n"
        "2026-01-05T15:10:00Z,1,1,1,1,1\n"
    )
    svc = build_services(
        settings, clock=clock, integrations=IntegrationRegistry([_MeanCloseIntegration()])
    )
    try:
        model = svc.models.register("quality", "test-mean", "nasdaq", {})
        job = svc.training.submit(
            model["id"],
            {"adapter_id": "csv_nasdaq", "symbol": "ABC", "timeframe": "5m"},
            run_inline=True,
        )
        assert job["status"] == "failed"
        assert job["error"] == "dataset_gap_review_required"
        assert job["dataset"]["quality"]["candidate_missing_bars"] == 1
        assert svc.models.get(model["id"])["metrics"] is None
    finally:
        svc.close()


def test_training_owns_shared_lease_until_background_work_finishes(settings, clock):
    started, finish = Event(), Event()

    class BlockingIntegration(_MeanCloseIntegration):
        def train(self, params, dataset):
            started.set()
            if not finish.wait(10):
                raise RuntimeError("fixture synchronization timeout")
            return super().train(params, dataset)

    root = settings.data_dir / "csv" / "nasdaq"
    root.mkdir(parents=True)
    (root / "ABC_1d.csv").write_text(
        "open_time,open,high,low,close,volume\n2026-01-01T00:00:00Z,1,1,1,1,1\n"
    )
    svc = build_services(
        settings, clock=clock, integrations=IntegrationRegistry([BlockingIntegration()])
    )
    model = svc.models.register("lease-test", "test-mean", "nasdaq", {})
    dataset = {"adapter_id": "csv_nasdaq", "symbol": "ABC", "timeframe": "1d"}
    try:
        with svc.research_gate.reserve("simulation"):
            with pytest.raises(ResearchBlocked, match="RESEARCH_WORKER_BUSY"):
                svc.training.submit(model["id"], dataset)
        assert svc.training.list_jobs() == []
        job = svc.training.submit(model["id"], dataset)
        assert started.wait(5)
        with pytest.raises(ResearchBlocked, match="RESEARCH_WORKER_BUSY"):
            svc.research_gate.acquire("simulation")
        with pytest.raises(ResearchBlocked, match="RESEARCH_WORKER_BUSY"):
            svc.training.submit(model["id"], dataset)
        assert len(svc.training.list_jobs()) == 1
    finally:
        finish.set()
        svc.close()
    assert svc.training.get_job(job["id"])["status"] == "succeeded"
    assert svc.research_gate.status()["active_workload"] is None
    with pytest.raises(ResearchBlocked, match="TRAINING_SERVICE_CLOSED"):
        svc.training.submit(model["id"], dataset)
