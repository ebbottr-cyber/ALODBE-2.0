"""Training crash recovery and the isolated worker's time and memory caps."""

import importlib.util
import json
import sys

import pytest

from alodbe.core.isolated import IsolatedWorkerError, WorkerLimits, run_isolated
from alodbe.services import build_services

CHILD = [sys.executable, "-I", "-c"]


def _orphan(svc):
    model = svc.models.register("orphan", "lightgbm", "nasdaq", {})
    with svc.db.transaction() as conn:
        conn.execute("UPDATE ai_models SET status='training' WHERE id=?", (model["id"],))
        conn.execute(
            "INSERT INTO ai_training_jobs(model_id,status,dataset,created_at,started_at) "
            "VALUES(?,?,?,?,?)",
            (model["id"], "running", json.dumps({"symbol": "X"}), "2026-01-01", "2026-01-01"),
        )
        job_id = conn.execute("SELECT MAX(id) FROM ai_training_jobs").fetchone()[0]
    return model["id"], job_id


def test_restart_releases_jobs_left_running_by_a_crash(settings, clock):
    first = build_services(settings, clock=clock)
    model_id, job_id = _orphan(first)
    first.close()
    # Simulated crash: the process died without the worker finishing the job.
    second = build_services(settings, clock=clock)
    try:
        job = second.training.get_job(job_id)
        assert job["status"] == "failed"
        assert job["error"] == "interrupted_by_restart"
        assert job["finished_at"]
        model = second.models.get(model_id)
        assert model["status"] == "failed" and model["metrics"] is None
        with second.db.connection() as conn:
            busy = conn.execute(
                "SELECT COUNT(*) FROM ai_training_jobs WHERE status IN ('queued','running')"
            ).fetchone()[0]
        assert busy == 0
        assert second.training.recover_interrupted() == 0
    finally:
        second.close()


def test_isolated_worker_returns_output_and_peak_memory():
    outcome = run_isolated(
        [*CHILD, "import sys; sys.stdout.write(sys.stdin.read().upper())"],
        b"hello",
        WorkerLimits(timeout_seconds=60, max_rss_mib=1024),
    )
    assert outcome.stdout == b"HELLO"
    if sys.platform.startswith("linux") or sys.platform == "win32":
        assert outcome.peak_rss_mib > 0


def test_isolated_worker_killed_on_timeout():
    with pytest.raises(IsolatedWorkerError) as info:
        run_isolated(
            [*CHILD, "import time; time.sleep(60)"],
            b"",
            WorkerLimits(timeout_seconds=1, max_rss_mib=1024),
        )
    assert info.value.reason == "worker_timeout"


@pytest.mark.skipif(
    not (sys.platform.startswith("linux") or sys.platform == "win32"),
    reason="peak memory is measured on Linux and Windows only",
)
def test_isolated_worker_killed_when_memory_cap_exceeded():
    code = (
        "import time\nblocks = []\nfor _ in range(40):\n"
        "    blocks.append(bytearray(32 * 1024 * 1024))\n    time.sleep(0.05)\ntime.sleep(30)"
    )
    with pytest.raises(IsolatedWorkerError) as info:
        run_isolated([*CHILD, code], b"", WorkerLimits(timeout_seconds=60, max_rss_mib=256))
    assert info.value.reason == "worker_memory_limit_exceeded"


def test_isolated_worker_stopped_on_host_memory_emergency():
    with pytest.raises(IsolatedWorkerError) as info:
        run_isolated(
            [*CHILD, "import time; time.sleep(60)"],
            b"",
            WorkerLimits(timeout_seconds=60, max_rss_mib=1024),
            host_emergency=lambda: "HOST_MEMORY_CRITICAL",
        )
    assert info.value.reason == "worker_stopped_host_memory_critical"


def test_isolated_worker_failure_is_reported_not_hidden():
    with pytest.raises(IsolatedWorkerError) as info:
        run_isolated(
            [*CHILD, "raise SystemExit(3)"], b"", WorkerLimits(timeout_seconds=60, max_rss_mib=512)
        )
    assert info.value.reason == "worker_failed"


def test_isolated_worker_gets_no_alodbe_settings(monkeypatch):
    monkeypatch.setenv("ALODBE_ACCESS_TOKEN", "x" * 40)
    outcome = run_isolated(
        [*CHILD, "import os; print(sorted(k for k in os.environ if k.startswith('ALODBE')))"],
        b"",
        WorkerLimits(timeout_seconds=60, max_rss_mib=512),
    )
    assert outcome.stdout.strip() == b"[]"


@pytest.mark.parametrize(
    "limits", [(0, 512), (60, 1), (60, 10**9)], ids=["timeout", "tiny", "huge"]
)
def test_invalid_worker_limits_rejected(limits):
    with pytest.raises(ValueError):
        WorkerLimits(*limits)


def test_real_lightgbm_training_runs_in_isolated_process_and_cap_applies(settings, clock):
    if importlib.util.find_spec("lightgbm") is None:
        import os

        if os.environ.get("ALODBE_REQUIRE_ML_TESTS") == "1":
            pytest.fail("required ML package missing: lightgbm")
        pytest.skip("optional ML library not installed")
    from tests.test_supervised import fixture_dataset

    dataset = fixture_dataset()
    root = settings.data_dir / "csv" / "nasdaq"
    root.mkdir(parents=True)
    lines = ["open_time,open,high,low,close,volume"]
    for b in dataset.candles:
        lines.append(f"{b.open_time.isoformat()},{b.open},{b.high},{b.low},{b.close},{b.volume}")
    (root / "ABC_1d.csv").write_text("\n".join(lines), encoding="utf-8")
    spec = {"adapter_id": "csv_nasdaq", "symbol": "ABC", "timeframe": "1d"}
    svc = build_services(settings, clock=clock)
    try:
        model = svc.models.register("iso-lgbm", "lightgbm", "nasdaq", {})
        job = svc.training.submit(model["id"], spec, run_inline=True)
        assert job["status"] == "succeeded", job["error"]
        worker = job["metrics"]["worker"]
        assert worker["isolated_process"] is True
        assert worker["peak_rss_mib"] > 0
        assert svc.training.artifact_metadata(job["id"])["integrity_verified"] is True
    finally:
        svc.close()
    # The same real training under a cap below its measured peak is rejected.
    measured = worker["peak_rss_mib"]
    limits = WorkerLimits(timeout_seconds=600, max_rss_mib=64)
    object.__setattr__(limits, "max_rss_mib", max(1, int(measured // 2)))  # test-only bypass
    svc = build_services(settings, clock=clock)
    svc.training._limits = limits
    try:
        model = svc.models.register("iso-lgbm-capped", "lightgbm", "nasdaq", {})
        job = svc.training.submit(model["id"], spec, run_inline=True)
        assert job["status"] == "failed"
        assert job["error"] == "worker_memory_limit_exceeded"
        assert job["metrics"] is None
        assert svc.models.get(model["id"])["status"] == "failed"
        with svc.db.connection() as conn:
            assert conn.execute("SELECT COUNT(*) FROM paper_orders").fetchone()[0] == 0
            assert (
                conn.execute(
                    "SELECT COUNT(*) FROM ai_research_artifacts WHERE job_id=?", (job["id"],)
                ).fetchone()[0]
                == 0
            )
    finally:
        svc.close()


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="process-group check (Linux)")
def test_isolated_worker_kills_grandchildren_with_the_tree(tmp_path):
    import os
    import time

    marker = tmp_path / "grandchild.pid"
    code = (
        "import subprocess,sys,pathlib;"
        "p=subprocess.Popen([sys.executable,'-c','import time; time.sleep(60)']);"
        f"pathlib.Path({str(marker)!r}).write_text(str(p.pid))"
    )
    run_isolated(CHILD + [code], b"", WorkerLimits(30, 256))
    pid = int(marker.read_text())
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            break
        # A killed but unreaped zombie still counts as gone.
        try:
            if open(f"/proc/{pid}/stat").read().split(") ")[1].startswith("Z"):
                break
        except OSError:
            break
        time.sleep(0.05)
    else:
        pytest.fail("grandchild survived the isolated run")


def test_live_training_job_is_not_recovered_while_owner_alive(settings, clock):
    svc = build_services(settings, clock=clock)
    try:
        model_id, job_id = _orphan(svc)
        import os

        from alodbe.core.procident import process_start_token

        with svc.db.transaction() as conn:
            conn.execute(
                "UPDATE ai_training_jobs SET owner_instance='other',owner_pid=?,owner_started=? "
                "WHERE id=?",
                (os.getpid(), process_start_token(os.getpid()), job_id),
            )
        assert svc.training.recover_interrupted() == 0  # owner process is alive
        assert svc.training.get_job(job_id)["status"] == "running"
        with svc.db.transaction() as conn:
            conn.execute(
                "UPDATE ai_training_jobs SET owner_started='linux:0' WHERE id=?", (job_id,)
            )
        assert svc.training.recover_interrupted() == 1  # PID reused: not the same process
    finally:
        svc.close()
