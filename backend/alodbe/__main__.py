"""Entry point: ``python -m alodbe`` starts the API on the single backend port."""

from __future__ import annotations

import uvicorn

from alodbe.config import get_settings


def main() -> None:
    settings = get_settings()
    uvicorn.run(
        "alodbe.main:create_app",
        factory=True,
        host=settings.host,
        port=settings.port,
        log_level=settings.log_level.lower(),
        workers=1,  # single process: SQLite + low resource footprint
    )


if __name__ == "__main__":
    main()
