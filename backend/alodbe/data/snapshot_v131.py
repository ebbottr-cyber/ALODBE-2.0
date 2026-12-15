"""Explicit offline CLI: create a consistent V131 archive in ALODBE's data directory."""

from __future__ import annotations

import argparse
from pathlib import Path

from alodbe.data.v131_archive import create_snapshot


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True, type=Path)
    parser.add_argument("--data-dir", required=True, type=Path)
    args = parser.parse_args()
    path = create_snapshot(args.source, args.data_dir)
    print(f"SNAPSHOT_CREATED: {path}")
    print("SOURCE_OPENED_READ_ONLY: TRUE")
    print("REAL_ORDERS: FALSE")


if __name__ == "__main__":
    main()
