"""Create a commit-bound source + built PWA package; do not package runtime data."""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import re
import stat
import subprocess
from pathlib import Path, PurePosixPath
from zipfile import ZIP_DEFLATED, ZipFile

MANIFEST = "release-manifest.json"
ROOT = Path(__file__).resolve().parent.parent
ALLOWED_ROOTS = {"backend", "frontend", "scripts", "docs"}
ALLOWED_FILES = {"README.md", "PROJECT_PLAN.md", "AGENTS.md", ".env.example", "FINAL_PROGRESS.md"}
FORBIDDEN_PARTS = {"var", "node_modules", ".git", ".venv", "secrets", "__pycache__"}


def safe_name(name: str) -> bool:
    p = PurePosixPath(name)
    return (
        bool(p.parts)
        and not p.is_absolute()
        and p.as_posix() == name
        and all(
            part not in FORBIDDEN_PARTS
            and part not in (".", "..")
            and not any(c in part for c in '\\:*?"<>|')
            and not part.endswith((".", " "))
            for part in p.parts
        )
        and (p.parts[0] in ALLOWED_ROOTS or name in ALLOWED_FILES)
        and not any(
            part.startswith(".env") and part != ".env.example" for part in p.parts
        )
        and p.suffix.lower() not in {".db", ".sqlite", ".sqlite3", ".pem", ".key", ".log"}
    )


def build(output: Path, expected_commit: str) -> Path:
    if not re.fullmatch(r"[0-9a-f]{64}", expected_commit):
        raise ValueError("expected_sha256_commit_required")
    actual = subprocess.check_output(["git", "-C", str(ROOT), "rev-parse", "HEAD"], text=True).strip()
    if actual != expected_commit:
        raise ValueError("release_commit_mismatch")
    for args in (["diff", "--quiet"], ["diff", "--cached", "--quiet"]):
        subprocess.run(["git", "-C", str(ROOT), *args], check=True)
    dist = ROOT / "frontend" / "dist"
    if not (dist / "index.html").is_file() or not (dist / "sw.js").is_file():
        raise ValueError("built_pwa_required")
    archive = subprocess.check_output(
        ["git", "-C", str(ROOT), "archive", "--format=zip", expected_commit]
    )
    entries: dict[str, bytes] = {}
    with ZipFile(io.BytesIO(archive)) as source:
        for item in source.infolist():
            if item.is_dir() or not safe_name(item.filename):
                continue
            if stat.S_ISLNK(item.external_attr >> 16):
                raise ValueError("source_symlink_not_permitted")
            entries[item.filename] = source.read(item)
    for file in sorted(dist.rglob("*")):
        if file.is_symlink():
            raise ValueError("frontend_symlink_not_permitted")
        if file.is_file():
            name = file.relative_to(ROOT).as_posix()
            if not safe_name(name) or name in entries:
                raise ValueError("invalid_or_duplicate_frontend_entry")
            entries[name] = file.read_bytes()
    required = {
        "scripts/windows_deploy.py",
        "scripts/install_windows.ps1",
        "scripts/start_windows.ps1",
        "scripts/configure_windows.ps1",
        "scripts/verify_windows.ps1",
        "scripts/update_windows.ps1",
        "scripts/apply_windows_package.ps1",
        "scripts/stop_windows.ps1",
        "scripts/backup_windows.ps1",
        "scripts/rollback_windows.ps1",
        "docs/KURULUM_TR.md",
        "docs/TEST_RAPORU_V2.0.025.md",
        "backend/requirements/windows-py312-full.lock",
        "backend/requirements/windows-py312-build.lock",
        "backend/pyproject.toml",
        "frontend/dist/index.html",
    }
    if not required <= entries.keys():
        raise ValueError("package_required_files_missing")
    if len({n.casefold() for n in entries}) != len(entries):
        raise ValueError("case_insensitive_package_collision")
    version = re.search(rb'__version__ = "([0-9.]+)"', entries["backend/alodbe/__init__.py"])
    label = re.search(rb'RELEASE_LABEL = "([A-Z0-9.]+)"', entries["backend/alodbe/__init__.py"])
    if version is None or label is None:
        raise ValueError("package_version_missing")
    manifest = {
        "schema": "alodbe.windows_release.v1",
        "commit": actual,
        "version": version.group(1).decode(),
        "release": label.group(1).decode(),
        "files": {n: hashlib.sha256(v).hexdigest() for n, v in sorted(entries.items())},
        "real_orders_allowed": False,
        "dependencies_bundled": False,
    }
    output = output.resolve()
    with output.open("xb") as stream:
        with ZipFile(stream, "w", ZIP_DEFLATED, compresslevel=6) as target:
            for name, value in sorted(entries.items()):
                target.writestr(name, value)
            target.writestr(MANIFEST, json.dumps(manifest, indent=2) + "\n")
    return output


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--commit", required=True)
    args = parser.parse_args()
    result = build(args.output, args.commit)
    print("PACKAGE:", result)
    print("SHA256:", hashlib.sha256(result.read_bytes()).hexdigest())
