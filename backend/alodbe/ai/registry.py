"""AI Academy: integration registry, model registry and training job service."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import sqlite3
import sys
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from datetime import datetime
from typing import Any

from alodbe.ai.artifact_review import TREE_FORMATS
from alodbe.ai.contracts import (
    AIIntegration,
    Capability,
    IntegrationUnavailableError,
    TrainingDataset,
    TrainingResult,
)
from alodbe.ai.integrations.catalog import ALL_INTEGRATIONS
from alodbe.ai.supervised import DAILY_RESEARCH_ALGORITHMS, EQUITIES, MAX_BARS
from alodbe.ai.training_worker import MARKER, decode_result, encode_dataset
from alodbe.core.clock import Clock, utc_iso
from alodbe.core.db import Database
from alodbe.core.isolated import IsolatedWorkerError, WorkerLimits, run_isolated
from alodbe.core.procident import kill_verified, process_start_token, same_process_alive
from alodbe.core.resources import ResearchBlocked, ResearchGate
from alodbe.data.base import Timeframe
from alodbe.data.quality import assess_candles
from alodbe.data.registry import DataSourceRegistry
from alodbe.markets.registry import MarketRegistry

log = logging.getLogger(__name__)

MODEL_STATUSES = ("registered", "training", "trained", "failed", "archived")
JOB_STATUSES = ("queued", "running", "succeeded", "failed")
#: A trained model is never retrained in place: a new version keeps the old one intact.
TRAINABLE_MODEL_STATUSES = ("registered", "failed")
DEFAULT_TRAINING_LIMITS = WorkerLimits(timeout_seconds=3600, max_rss_mib=4096)
HEARTBEAT_SECONDS = 10.0


class IntegrationRegistry:
    def __init__(self, integrations: list[AIIntegration] | None = None) -> None:
        items = integrations if integrations is not None else [c() for c in ALL_INTEGRATIONS]
        self._items: dict[str, AIIntegration] = {}
        for item in items:
            self.register(item)

    def register(self, integration: AIIntegration) -> None:
        key = integration.descriptor.id
        if key in self._items:
            raise ValueError(f"integration already registered: {key}")
        self._items[key] = integration

    def get(self, integration_id: str) -> AIIntegration:
        try:
            return self._items[integration_id]
        except KeyError:
            raise KeyError(f"unknown integration: {integration_id}") from None

    def all(self) -> list[AIIntegration]:
        return list(self._items.values())


def _model_row(row: sqlite3.Row) -> dict[str, Any]:
    d = dict(row)
    d["params"] = json.loads(d["params"])
    d["metrics"] = json.loads(d["metrics"]) if d["metrics"] else None
    return d


def _job_row(row: sqlite3.Row) -> dict[str, Any]:
    d = dict(row)
    d["dataset"] = json.loads(d["dataset"])
    d["metrics"] = json.loads(d["metrics"]) if d["metrics"] else None
    return d


class ModelRegistry:
    """Persistent catalogue of models. Metrics are only ever written by a finished job."""

    def __init__(self, db: Database, integrations: IntegrationRegistry, clock: Clock) -> None:
        self._db = db
        self._integrations = integrations
        self._clock = clock

    def register(
        self, name: str, integration_id: str, market_id: str | None, params: dict[str, Any]
    ) -> dict[str, Any]:
        self._integrations.get(integration_id)  # validates id
        if not name.strip():
            raise ValueError("model name is required")
        now = utc_iso(self._clock.now())
        with self._db.transaction() as conn:
            version = conn.execute(
                "SELECT COALESCE(MAX(version),0)+1 FROM ai_models WHERE name=?", (name,)
            ).fetchone()[0]
            cur = conn.execute(
                "INSERT INTO ai_models(name,integration,market_id,version,status,params,"
                "created_at,updated_at) VALUES(?,?,?,?,?,?,?,?)",
                (
                    name,
                    integration_id,
                    market_id,
                    version,
                    "registered",
                    json.dumps(params),
                    now,
                    now,
                ),
            )
            model_id = cur.lastrowid
        return self.get(model_id)

    def get(self, model_id: int) -> dict[str, Any]:
        with self._db.connection() as conn:
            row = conn.execute("SELECT * FROM ai_models WHERE id=?", (model_id,)).fetchone()
        if row is None:
            raise KeyError(f"model {model_id} not found")
        return _model_row(row)

    def list(self) -> list[dict[str, Any]]:
        with self._db.connection() as conn:
            rows = conn.execute("SELECT * FROM ai_models ORDER BY id").fetchall()
        return [_model_row(r) for r in rows]

    def set_status(self, model_id: int, status: str, **fields: Any) -> None:
        if status not in MODEL_STATUSES:
            raise ValueError(f"invalid model status {status}")
        sets = ["status=?", "updated_at=?"]
        values: list[Any] = [status, utc_iso(self._clock.now())]
        if "metrics" in fields:
            sets.append("metrics=?")
            values.append(json.dumps(fields["metrics"]))
        if "artifact_path" in fields:
            sets.append("artifact_path=?")
            values.append(fields["artifact_path"])
        with self._db.transaction() as conn:
            conn.execute(f"UPDATE ai_models SET {', '.join(sets)} WHERE id=?", (*values, model_id))


class TrainingService:
    """Queues and runs training jobs, one at a time (low resource use).

    A job can only be submitted when the model's integration is READY and supports
    training; otherwise :class:`IntegrationUnavailableError` is raised and nothing is
    queued. Data is loaded from a registered data adapter, never generated.
    """

    def __init__(
        self,
        db: Database,
        models: ModelRegistry,
        integrations: IntegrationRegistry,
        data_sources: DataSourceRegistry,
        clock: Clock,
        executor: ThreadPoolExecutor | None = None,
        research_gate: ResearchGate | None = None,
        limits: WorkerLimits = DEFAULT_TRAINING_LIMITS,
    ) -> None:
        self._db = db
        self._models = models
        self._integrations = integrations
        self._data = data_sources
        self._clock = clock
        self._executor = executor
        self._owns_executor = executor is None
        self._research_gate = research_gate or ResearchGate()
        self._limits = limits
        self._closed = False
        #: Ownership of jobs this service runs (DB lease); identity of this process.
        self.instance_id = uuid.uuid4().hex
        self._owner_pid = os.getpid()
        self._owner_started = process_start_token(self._owner_pid)

    def recover_interrupted(self) -> int:
        """Fail only jobs whose owning process is gone; safe to call at any time.

        A job is left alone while it belongs to this service or to a live process
        with the recorded PID *and* start time. A dead owner's job is failed
        atomically (conditional update), and its worker child, if still running
        with the recorded identity, is terminated as an orphan first. Rows from
        before migration 8 carry no owner and count as dead (the database is
        protected by the single-instance lock).
        """
        now = utc_iso(self._clock.now())
        recovered = 0
        with self._db.connection() as conn:
            rows = conn.execute(
                "SELECT * FROM ai_training_jobs WHERE status IN ('queued','running')"
            ).fetchall()
        for row in rows:
            if row["owner_instance"] == self.instance_id:
                continue
            if same_process_alive(row["owner_pid"], row["owner_started"]):
                continue
            if row["worker_pid"] and row["worker_started"]:
                if kill_verified(row["worker_pid"], row["worker_started"]):
                    log.warning("terminated orphan training worker pid=%s", row["worker_pid"])
            with self._db.transaction() as conn:
                updated = conn.execute(
                    "UPDATE ai_training_jobs SET status='failed',error=?,finished_at=? "
                    "WHERE id=? AND status IN ('queued','running') AND owner_instance IS ?",
                    ("interrupted_by_restart", now, row["id"], row["owner_instance"]),
                ).rowcount
                if updated:
                    conn.execute(
                        "UPDATE ai_models SET status='failed',metrics=NULL,artifact_path=NULL,"
                        "updated_at=? WHERE id=? AND status='training'",
                        (now, row["model_id"]),
                    )
                    recovered += 1
        if recovered:
            log.warning("Marked %d interrupted training job(s) as failed", recovered)
        return recovered

    def _heartbeat(self, job_id: int, stop: threading.Event) -> None:
        while not stop.wait(HEARTBEAT_SECONDS):
            try:
                with self._db.transaction() as conn:
                    conn.execute(
                        "UPDATE ai_training_jobs SET heartbeat_at=? WHERE id=? "
                        "AND owner_instance=?",
                        (utc_iso(self._clock.now()), job_id, self.instance_id),
                    )
            except sqlite3.Error:
                log.warning("training heartbeat write failed for job %s", job_id)

    def _record_worker(self, job_id: int, pid: int) -> None:
        with self._db.transaction() as conn:
            conn.execute(
                "UPDATE ai_training_jobs SET worker_pid=?, worker_started=? "
                "WHERE id=? AND owner_instance=?",
                (pid, process_start_token(pid), job_id, self.instance_id),
            )

    def _pool(self) -> ThreadPoolExecutor:
        if self._executor is None:
            self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="ai-train")
        return self._executor

    def shutdown(self) -> None:
        self._closed = True
        if self._executor is not None and self._owns_executor:
            self._executor.shutdown(wait=True, cancel_futures=False)
            self._executor = None

    def submit(
        self, model_id: int, dataset: dict[str, Any], run_inline: bool = False
    ) -> dict[str, Any]:
        if self._closed:
            raise ResearchBlocked("TRAINING_SERVICE_CLOSED")
        model = self._models.get(model_id)
        if model["status"] not in TRAINABLE_MODEL_STATUSES:
            raise ValueError("model_not_trainable_register_new_version")
        integration = self._integrations.get(model["integration"])
        integration.ensure_ready(Capability.TRAIN)
        for key in ("symbol", "timeframe", "adapter_id"):
            if not dataset.get(key):
                raise ValueError(f"dataset.{key} is required")
        Timeframe(dataset["timeframe"])
        adapter = self._data.get(dataset["adapter_id"])  # KeyError if unknown
        if model["market_id"] and model["market_id"] not in adapter.info.markets:
            raise ValueError("dataset_market_mismatch")
        if model["integration"] in DAILY_RESEARCH_ALGORITHMS:
            if model["market_id"] not in EQUITIES or dataset["timeframe"] != "1d":
                raise ValueError("equity_daily_training_only")
            if adapter.info.requires_network:
                raise ValueError("supervised_training_requires_local_history")
            if model["params"]:
                raise ValueError("supervised_v1_requires_fixed_default_parameters")
        token = self._research_gate.acquire("training")
        job_id = None
        try:
            if self._closed:
                raise ResearchBlocked("TRAINING_SERVICE_CLOSED")
            now = utc_iso(self._clock.now())
            with self._db.transaction() as conn:
                if conn.execute(
                    "SELECT 1 FROM ai_training_jobs WHERE status IN ('queued','running') LIMIT 1"
                ).fetchone():
                    raise ResearchBlocked("training_worker_busy")
                cur = conn.execute(
                    "INSERT INTO ai_training_jobs(model_id,status,dataset,created_at,"
                    "owner_instance,owner_pid,owner_started,heartbeat_at) "
                    "VALUES(?,?,?,?,?,?,?,?)",
                    (
                        model_id,
                        "queued",
                        json.dumps(dataset),
                        now,
                        self.instance_id,
                        self._owner_pid,
                        self._owner_started,
                        now,
                    ),
                )
                job_id = cur.lastrowid
            if run_inline:
                self._run(job_id, token)
            else:
                self._pool().submit(self._run, job_id, token)
        except BaseException:
            try:
                if job_id is not None:
                    with self._db.transaction() as conn:
                        conn.execute(
                            "UPDATE ai_training_jobs SET status='failed',error=?,finished_at=? "
                            "WHERE id=? AND status='queued'",
                            ("training_submission_interrupted", utc_iso(self._clock.now()), job_id),
                        )
            finally:
                self._research_gate.release(token)
            raise
        return self.get_job(job_id)

    def _update_job(self, job_id: int, **fields: Any) -> None:
        cols = ", ".join(f"{k}=?" for k in fields)
        with self._db.transaction() as conn:
            conn.execute(
                f"UPDATE ai_training_jobs SET {cols} WHERE id=?", (*fields.values(), job_id)
            )

    def _run(self, job_id: int, token: str) -> None:
        stop = threading.Event()
        beat = threading.Thread(
            target=self._heartbeat, args=(job_id, stop), name=f"ai-heartbeat-{job_id}", daemon=True
        )
        beat.start()
        try:
            self._run_job(job_id, token)
        finally:
            stop.set()
            beat.join(timeout=5)
            self._research_gate.release(token)

    def _run_job(self, job_id: int, token: str) -> None:
        job = self.get_job(job_id)
        model = self._models.get(job["model_id"])
        integration = self._integrations.get(model["integration"])
        spec = job["dataset"]
        try:
            self._research_gate.recheck(token)
            self._update_job(job_id, status="running", started_at=utc_iso(self._clock.now()))
            self._models.set_status(model["id"], "training", metrics=None, artifact_path=None)
            adapter = self._data.get(spec["adapter_id"])
            start = datetime.fromisoformat(spec["start"]) if spec.get("start") else None
            end = datetime.fromisoformat(spec["end"]) if spec.get("end") else None
            if model["integration"] in DAILY_RESEARCH_ALGORITHMS:
                candles = adapter.fetch_candles(
                    spec["symbol"], Timeframe(spec["timeframe"]), start, end, limit=MAX_BARS + 1
                )
                if len(candles) > MAX_BARS:
                    raise ValueError("training_date_range_exceeds_10000_bars")
            else:
                candles = adapter.fetch_candles(
                    spec["symbol"], Timeframe(spec["timeframe"]), start, end
                )
            market_id = model["market_id"]
            if market_id is None and len(adapter.info.markets) == 1:
                market_id = adapter.info.markets[0]
            engine = MarketRegistry().get(market_id) if market_id else None
            quality = assess_candles(
                candles, spec["symbol"], Timeframe(spec["timeframe"]), self._clock.now(), engine
            )
            self._update_job(job_id, dataset=json.dumps({**spec, "quality": asdict(quality)}))
            if not quality.structurally_valid:
                raise ValueError("dataset_quality_rejected")
            if quality.candidate_missing_bars or quality.irregular_intervals:
                raise ValueError("dataset_gap_review_required")
            dataset = TrainingDataset(
                market_id=model["market_id"] or "",
                symbol=spec["symbol"],
                timeframe=spec["timeframe"],
                adapter_id=spec["adapter_id"],
                candles=tuple(candles),
            )
            self._research_gate.recheck(token)
            result = self._train(integration, model["params"], dataset, job_id)
            self._finish_success(job_id, model["id"], result)
        except Exception as exc:  # job failure is recorded, never hidden
            log.exception("training job %s failed", job_id)
            now = utc_iso(self._clock.now())
            with self._db.transaction() as conn:
                conn.execute(
                    "UPDATE ai_training_jobs SET status='failed',error=?,finished_at=? WHERE id=?",
                    (str(exc), now, job_id),
                )
                conn.execute(
                    "UPDATE ai_models SET status='failed',metrics=NULL,artifact_path=NULL,"
                    "updated_at=? WHERE id=?",
                    (now, model["id"]),
                )
            return

    def _train(
        self,
        integration: AIIntegration,
        params: dict[str, Any],
        dataset: TrainingDataset,
        job_id: int | None = None,
    ) -> TrainingResult:
        """Catalog integrations train in a child process with time and memory caps.

        Only integrations injected by tests (not in the catalog) run in-process.
        """
        if type(integration) not in ALL_INTEGRATIONS:
            return integration.train(params, dataset)
        payload = json.dumps(
            {
                "integration_id": integration.descriptor.id,
                "params": params,
                "dataset": encode_dataset(dataset),
            },
            allow_nan=False,
        ).encode("utf-8")
        try:
            outcome = run_isolated(
                [sys.executable, "-I", "-m", "alodbe.ai.training_worker"],
                payload,
                self._limits,
                host_emergency=self._research_gate.emergency,
                on_spawn=(lambda pid: self._record_worker(job_id, pid)) if job_id else None,
            )
        except IsolatedWorkerError as exc:
            if exc.detail:
                log.warning("training worker stderr: %s", exc.detail)
            raise RuntimeError(exc.reason) from None
        records = [
            line[len(MARKER) :]
            for line in outcome.stdout.decode("utf-8", errors="replace").splitlines()
            if line.startswith(MARKER)
        ]
        if len(records) != 1:
            raise RuntimeError("training_worker_result_missing")
        result = decode_result(records[0])
        result.metrics["worker"] = {
            "isolated_process": True,
            "peak_rss_mib": outcome.peak_rss_mib,
            "elapsed_seconds": outcome.elapsed_seconds,
            "max_rss_mib": self._limits.max_rss_mib,
            "timeout_seconds": self._limits.timeout_seconds,
        }
        return result

    def _finish_success(self, job_id: int, model_id: int, result: TrainingResult) -> None:
        metrics = dict(result.metrics)
        payload = None
        artifact = result.research_artifact
        if artifact is not None:
            format_id = artifact.get("format")
            if format_id not in (
                "lightgbm_native_text_v1",
                "xgboost_native_json_v1",
                "river_logistic_snapshot_v1",
                "qlib_ridge_snapshot_v1",
                "pytorch_mlp_snapshot_v1",
                "ppo_policy_snapshot_v1",
            ):
                raise ValueError("unsupported_research_artifact_format")
            payload = json.dumps(artifact, sort_keys=True, separators=(",", ":"), allow_nan=False)
            encoded = payload.encode("utf-8")
            if not 0 < len(encoded) <= 8 * 1024 * 1024:
                raise ValueError("research_artifact_size_limit")
            digest = hashlib.sha256(encoded).hexdigest()
            metrics.update(
                artifact_persisted=True,
                artifact_sha256=digest,
                artifact_format=format_id,
                artifact_bytes=len(encoded),
                execution_authorized=False,
            )
        metrics_json = json.dumps(metrics, allow_nan=False)
        now = utc_iso(self._clock.now())
        with self._db.transaction() as conn:
            if payload is not None:
                conn.execute(
                    "INSERT INTO ai_research_artifacts VALUES(?,?,?,?,?,?,?)",
                    (job_id, model_id, format_id, payload, digest, len(encoded), now),
                )
            conn.execute(
                "UPDATE ai_training_jobs SET status='succeeded',metrics=?,finished_at=? WHERE id=?",
                (metrics_json, now, job_id),
            )
            conn.execute(
                "UPDATE ai_models SET status='trained',metrics=?,artifact_path=?,updated_at=? "
                "WHERE id=?",
                (metrics_json, result.artifact_path, now, model_id),
            )

    def artifact_metadata(self, job_id: int) -> dict[str, Any]:
        with self._db.connection() as conn:
            row = conn.execute(
                "SELECT job_id,model_id,format,sha256,byte_count,created_at,payload "
                "FROM ai_research_artifacts WHERE job_id=?",
                (job_id,),
            ).fetchone()
        if row is None:
            raise KeyError(f"research artifact for job {job_id} not found")
        result = dict(row)
        raw = result.pop("payload").encode("utf-8")
        result["integrity_verified"] = (
            len(raw) == result["byte_count"] and hashlib.sha256(raw).hexdigest() == result["sha256"]
        )
        result["execution_authorized"] = False
        return result

    def _verified_artifact(self, job_id: int) -> dict:
        with self._db.connection() as conn:
            row = conn.execute(
                "SELECT format,sha256,byte_count,payload FROM ai_research_artifacts WHERE job_id=?",
                (job_id,),
            ).fetchone()
        if row is None:
            raise KeyError("research_artifact_missing")
        raw = row["payload"].encode("utf-8")
        if len(raw) != row["byte_count"] or hashlib.sha256(raw).hexdigest() != row["sha256"]:
            raise ValueError("research_artifact_integrity_failed")
        artifact = json.loads(raw)
        if artifact.get("format") != row["format"]:
            raise ValueError("research_artifact_format_mismatch")
        return {"job_id": job_id, "artifact": artifact, "sha256": row["sha256"]}

    def review_artifact(self, job_id: int, compare_job_id: int | None = None) -> dict:
        jobs = [self.get_job(job_id)]
        if compare_job_id is not None:
            if compare_job_id == job_id:
                raise ValueError("comparison_requires_distinct_jobs")
            jobs.append(self.get_job(compare_job_id))
        first = jobs[0]
        model = self._models.get(first["model_id"])
        digest = (first.get("metrics") or {}).get("dataset_sha256")
        for job in jobs:
            if job["status"] != "succeeded" or not digest:
                raise ValueError("research_inference_requires_completed_training")
            if (job["metrics"] or {}).get("dataset_sha256") != digest:
                raise ValueError("comparison_requires_identical_dataset")
            integration = self._integrations.get(self._models.get(job["model_id"])["integration"])
            integration.ensure_ready(Capability.TRAIN)
        with self._research_gate.reserve("artifact_inference") as token:
            artifacts = [self._verified_artifact(job["id"]) for job in jobs]
            if len(artifacts) == 2 and not all(
                item["artifact"]["format"] in TREE_FORMATS and item["artifact"].get("calibration")
                for item in artifacts
            ):
                raise ValueError("ensemble_requires_two_calibrated_tree_artifacts")
            spec = first["dataset"]
            quality = spec["quality"]
            adapter = self._data.get(spec["adapter_id"])
            bars = adapter.fetch_candles(
                spec["symbol"],
                Timeframe(spec["timeframe"]),
                datetime.fromisoformat(quality["first_open"]),
                datetime.fromisoformat(quality["last_open"]),
                limit=MAX_BARS + 1,
            )
            if len(bars) > MAX_BARS:
                raise ValueError("research_inference_bar_limit")
            dataset = TrainingDataset(
                model["market_id"],
                spec["symbol"],
                spec["timeframe"],
                spec["adapter_id"],
                tuple(bars),
            )
            self._research_gate.recheck(token)
            payload = json.dumps(
                {
                    "dataset_sha256": digest,
                    "dataset": encode_dataset(dataset),
                    "artifacts": artifacts,
                },
                allow_nan=False,
            ).encode("utf-8")
            try:
                output = run_isolated(
                    [sys.executable, "-I", "-m", "alodbe.ai.training_worker"],
                    payload,
                    WorkerLimits(min(self._limits.timeout_seconds, 120), self._limits.max_rss_mib),
                    host_emergency=self._research_gate.emergency,
                )
            except IsolatedWorkerError as exc:
                if exc.detail and "research_inference_dataset_changed" in exc.detail:
                    raise ValueError("research_inference_dataset_changed") from None
                raise IntegrationUnavailableError(exc.reason) from None
            records = [
                line[len(MARKER) :]
                for line in output.stdout.decode("utf-8").splitlines()
                if line.startswith(MARKER)
            ]
            if len(records) != 1:
                raise IntegrationUnavailableError("research_inference_worker_result_missing")
            return json.loads(records[0])

    def get_job(self, job_id: int) -> dict[str, Any]:
        with self._db.connection() as conn:
            row = conn.execute("SELECT * FROM ai_training_jobs WHERE id=?", (job_id,)).fetchone()
        if row is None:
            raise KeyError(f"training job {job_id} not found")
        return _job_row(row)

    def list_jobs(self, model_id: int | None = None) -> list[dict[str, Any]]:
        sql = "SELECT * FROM ai_training_jobs"
        args: tuple[Any, ...] = ()
        if model_id is not None:
            sql += " WHERE model_id=?"
            args = (model_id,)
        with self._db.connection() as conn:
            rows = conn.execute(sql + " ORDER BY id DESC", args).fetchall()
        return [_job_row(r) for r in rows]


__all__ = [
    "IntegrationRegistry",
    "IntegrationUnavailableError",
    "ModelRegistry",
    "TrainingService",
]
