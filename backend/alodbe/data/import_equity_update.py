"""Explicit local import CLI. Without --apply this is a dry-run."""

from __future__ import annotations

import argparse
import json
from dataclasses import asdict
from pathlib import Path

from alodbe.config import get_settings
from alodbe.core.clock import SystemClock
from alodbe.core.db import Database
from alodbe.data.base import Timeframe
from alodbe.data.equity_updates import EQUITY_MARKETS, EquitySeries, import_update


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--market", required=True, choices=EQUITY_MARKETS)
    parser.add_argument("--instrument-id", required=True)
    parser.add_argument("--timeframe", required=True, choices=[tf.value for tf in Timeframe])
    parser.add_argument("--source-id", required=True)
    parser.add_argument("--permission-ref", required=True)
    parser.add_argument("--price-basis", required=True, choices=["raw", "adjusted"])
    parser.add_argument("--csv", required=True, type=Path)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    series = EquitySeries(
        args.market,
        args.instrument_id,
        Timeframe(args.timeframe),
        args.source_id,
        args.permission_ref,
        args.price_basis,
    )
    db = Database(get_settings().db_path)
    result = import_update(db, SystemClock(), args.csv, series, apply=args.apply)
    print(json.dumps(asdict(result), ensure_ascii=False, indent=2))
    print("REAL_ORDERS: FALSE")


if __name__ == "__main__":
    main()
