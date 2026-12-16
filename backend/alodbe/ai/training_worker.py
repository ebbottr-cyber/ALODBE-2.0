"""Child-process training worker for catalog integrations.

Reads one JSON job from stdin (integration id, fixed parameters, candles that the
parent already loaded and quality-checked) and prints one marked JSON result. It
has no database handle, no ALODBE settings and no network data source: it can only
train on what it was given and return metrics plus a research artifact.
"""

from __future__ import annotations

import json
import sys
from datetime import datetime
from decimal import Decimal
from typing import Any

from alodbe.ai.contracts import TrainingDataset, TrainingResult
from alodbe.data.base import Candle, Timeframe

MARKER = "ALODBE_TRAINING_RESULT:"


def encode_dataset(dataset: TrainingDataset) -> dict[str, Any]:
    return {
        "market_id": dataset.market_id,
        "symbol": dataset.symbol,
        "timeframe": dataset.timeframe,
        "adapter_id": dataset.adapter_id,
        "candles": [
            [
                c.open_time.isoformat(),
                str(c.open),
                str(c.high),
                str(c.low),
                str(c.close),
                str(c.volume),
            ]
            for c in dataset.candles
        ],
    }


def decode_dataset(raw: dict[str, Any]) -> TrainingDataset:
    timeframe = Timeframe(raw["timeframe"])
    candles = tuple(
        Candle(
            raw["symbol"],
            timeframe,
            datetime.fromisoformat(row[0]),
            *(Decimal(v) for v in row[1:6]),
        )
        for row in raw["candles"]
    )
    return TrainingDataset(
        market_id=raw["market_id"],
        symbol=raw["symbol"],
        timeframe=raw["timeframe"],
        adapter_id=raw["adapter_id"],
        candles=candles,
    )


def encode_result(result: TrainingResult) -> str:
    return json.dumps(
        {
            "metrics": result.metrics,
            "artifact_path": result.artifact_path,
            "research_artifact": result.research_artifact,
        },
        allow_nan=False,
        separators=(",", ":"),
    )


def decode_result(text: str) -> TrainingResult:
    raw = json.loads(text)
    if not isinstance(raw.get("metrics"), dict):
        raise ValueError("training_worker_result_invalid")
    return TrainingResult(
        metrics=raw["metrics"],
        artifact_path=raw.get("artifact_path"),
        research_artifact=raw.get("research_artifact"),
    )


def main() -> int:
    from alodbe.ai.registry import IntegrationRegistry

    job = json.loads(sys.stdin.buffer.read().decode("utf-8"))
    if "artifacts" in job:
        from alodbe.ai.artifact_review import review_artifacts

        result = review_artifacts(
            decode_dataset(job["dataset"]), job["dataset_sha256"], job["artifacts"]
        )
        sys.stdout.write(MARKER + json.dumps(result, allow_nan=False) + "\n")
        return 0
    integration = IntegrationRegistry().get(job["integration_id"])
    result = integration.train(job["params"], decode_dataset(job["dataset"]))
    sys.stdout.write(MARKER + encode_result(result) + "\n")
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
