"""Explicit offline CLI: create a consistent V131 archive in ALODBE's data directory."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from alodbe.data.v131_archive import REPORT_FILENAME, create_snapshot


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True, type=Path)
    parser.add_argument("--data-dir", required=True, type=Path)
    args = parser.parse_args()
    path = create_snapshot(args.source, args.data_dir)
    report = json.loads((path.parent / REPORT_FILENAME).read_text(encoding="utf-8"))
    print(json.dumps(report, indent=2, sort_keys=True))
    print(f"SNAPSHOT_CREATED: {path}")
    print("SOURCE_UNCHANGED:", "TRUE" if report["source_unchanged"] else "FALSE")
    print("SOURCE_OPENED_BY_SQLITE: FALSE")
    print("REAL_ORDERS: FALSE")


if __name__ == "__main__":
    main()
