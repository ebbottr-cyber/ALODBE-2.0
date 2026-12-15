"""Host admission tests use explicit fixture measurements, plus a real OS probe."""

import sys

import pytest

from alodbe.core.resources import MIB, MemorySample, ResearchBlocked, ResearchGate, probe_memory


def memory(total_mib=20480, available_mib=10240):
    return MemorySample(total_mib * MIB, available_mib * MIB)


@pytest.mark.parametrize(
    ("sample", "reason"),
    [
        (None, "HOST_MEMORY_UNKNOWN"),
        (memory(20480, 1000), "HOST_MEMORY_HEADROOM_LOW"),
        (memory(20480, 3072), "HOST_MEMORY_USAGE_HIGH"),
    ],
)
def test_admission_fails_closed(sample, reason):
    gate = ResearchGate(probe=lambda: sample)
    assert gate.status()["reason"] == reason
    with pytest.raises(ResearchBlocked, match=reason):
        gate.acquire("training")
    assert gate.status()["active_workload"] is None


def test_shared_slot_and_owned_release():
    gate = ResearchGate(probe=memory)
    with gate.reserve("simulation") as token:
        assert gate.status()["active_workload"] == "simulation"
        gate.release("different-token")
        with pytest.raises(ResearchBlocked, match="RESEARCH_WORKER_BUSY"):
            gate.acquire("training")
        gate.recheck(token)
    assert gate.status()["admission_allowed"] is True
    with pytest.raises(RuntimeError, match="test failure"), gate.reserve("training"):
        raise RuntimeError("test failure")
    assert gate.status()["active_workload"] is None


def test_memory_rechecked_before_expensive_work():
    sample = memory()
    gate = ResearchGate(probe=lambda: sample)
    with gate.reserve("training") as token:
        sample = memory(20480, 1024)
        with pytest.raises(ResearchBlocked, match="HOST_MEMORY_HEADROOM_LOW"):
            gate.recheck(token)
        assert not gate.status()["admission_allowed"]
    assert gate.status()["active_workload"] is None


def test_real_host_probe():
    # This imported function is the original OS probe, not the test fixture.
    if sys.platform != "win32" and not sys.platform.startswith("linux"):
        pytest.skip("Windows/Linux host probe only")
    sample = probe_memory()
    assert isinstance(sample, MemorySample)
    assert 0 <= sample.available_bytes <= sample.total_bytes


def test_health_reports_policy_without_claiming_hard_limit(client):
    result = client.get("/api/health/detailed").json()["research_resources"]
    assert result["total_mib"] == 20480
    assert result["available_mib"] == 10240
    assert result["used_pct"] == 50
    assert result["admission_allowed"] is True
    assert result["hard_memory_limit"] is False
    assert result["existing_services_controlled"] is False


def test_training_and_backtest_share_same_service_gate(client, services):
    query = {
        "adapter_id": "csv_nasdaq",
        "symbol": "ABC",
        "initial_cash": "10000",
        "entry_budget": "1000",
        "fee_bps": "10",
        "slippage_bps": "20",
    }
    with services.research_gate.reserve("training"):
        result = client.get("/api/markets/nasdaq/equity-research", params=query)
        assert result.status_code == 409
        assert result.json()["detail"] == "RESEARCH_WORKER_BUSY"
    assert services.research_gate.status()["admission_allowed"] is True
    assert services.training.list_jobs() == []
