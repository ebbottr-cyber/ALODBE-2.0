"""Fresh Windows install only. No service, firewall, scheduled-task or old-ledger edits."""

from __future__ import annotations

import argparse
import ctypes
import hashlib
import http.client
import json
import os
import re
import secrets
import shutil
import socket
import stat
import subprocess
import sys
import threading
import time
import venv
from pathlib import Path, PurePosixPath

SOURCE = Path(__file__).resolve().parent.parent
SCHEMA = "alodbe.windows_release.v1"
RUNTIME = "install-receipt.json"
FULL_EXTRAS = "ai-lightgbm,ai-river,ai-qlib,ai-torch,ai-rl,ai-vectorbt,ai-nautilus"
GIB = 1024**3


def require_windows() -> None:
    if sys.platform != "win32" or sys.version_info[:2] != (3, 12):
        raise RuntimeError("WINDOWS_PYTHON_312_REQUIRED")


def no_reparse(path: Path) -> None:
    for candidate in (path, *path.parents):
        try:
            info = candidate.lstat()
        except FileNotFoundError:
            continue
        if candidate.is_symlink() or getattr(info, "st_file_attributes", 0) & (
            stat.FILE_ATTRIBUTE_REPARSE_POINT
        ):
            raise ValueError("REPARSE_PATH_REFUSED")


def sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def verified_manifest(root: Path, expected: str | None = None) -> dict:
    no_reparse(root)
    manifest_path = root / "release-manifest.json"
    no_reparse(manifest_path)
    if manifest_path.stat().st_size > 1024 * 1024:
        raise ValueError("MANIFEST_SIZE_LIMIT")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    commit = manifest["commit"]
    if (
        manifest["schema"] != SCHEMA
        or not re.fullmatch(r"[0-9a-f]{64}", commit)
        or (expected is not None and commit != expected)
        or manifest["real_orders_allowed"] is not False
    ):
        raise ValueError("RELEASE_MANIFEST_MISMATCH")
    files = manifest["files"]
    if not isinstance(files, dict) or not 1 <= len(files) <= 3000:
        raise ValueError("MANIFEST_FILE_LIMIT")
    if len({n.casefold() for n in files}) != len(files):
        raise ValueError("MANIFEST_PATH_COLLISION")
    for name, digest in files.items():
        rel = PurePosixPath(name)
        if (
            not rel.parts
            or rel.is_absolute()
            or rel.as_posix() != name
            or any(
                part in (".", "..")
                or part.endswith((".", " "))
                or any(c in part for c in '\\:*?"<>|')
                for part in rel.parts
            )
            or rel.parts[0] not in (
                "backend", "frontend", "scripts", "docs", "README.md",
                "PROJECT_PLAN.md", "AGENTS.md", ".env.example",
            )
            or not re.fullmatch(r"[0-9a-f]{64}", digest)
        ):
            raise ValueError("UNSAFE_MANIFEST_PATH_OR_HASH")
        source = root.joinpath(*rel.parts)
        no_reparse(source)
        if not source.is_file() or sha256(source) != digest:
            raise ValueError(f"PACKAGE_FILE_HASH_MISMATCH: {name}")
    for name in ("backend/pyproject.toml", "frontend/dist/index.html", "scripts/windows_deploy.py"):
        if name not in files:
            raise ValueError("PACKAGE_REQUIRED_FILE_MISSING")
    return manifest


def check_port(port: int) -> None:
    if not 1024 <= port <= 65535:
        raise ValueError("PORT_OUTSIDE_ALLOWED_RANGE")
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        try:
            sock.bind(("127.0.0.1", port))
        except OSError as exc:
            raise RuntimeError(f"PORT_NOT_AVAILABLE: {port}; existing service preserved") from exc


class Blob(ctypes.Structure):
    _fields_ = [("size", ctypes.c_uint32), ("data", ctypes.POINTER(ctypes.c_ubyte))]


def dpapi(value: bytes, *, protect: bool) -> bytes:
    # Current Windows user only; never pass a token on a command line.
    crypt = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    buffer = (ctypes.c_ubyte * len(value)).from_buffer_copy(value)
    source = Blob(len(value), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_ubyte)))
    result = Blob()
    fn = crypt.CryptProtectData if protect else crypt.CryptUnprotectData
    fn.argtypes = [
        ctypes.POINTER(Blob), ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
        ctypes.c_void_p, ctypes.c_uint32, ctypes.POINTER(Blob),
    ]
    fn.restype = ctypes.c_int
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    kernel.LocalFree.restype = ctypes.c_void_p
    if not fn(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(result)):
        raise OSError("WINDOWS_DPAPI_FAILED")
    try:
        return ctypes.string_at(result.data, result.size)
    finally:
        kernel.LocalFree(result.data)


def child_env() -> dict[str, str]:
    return {
        k: v for k, v in os.environ.items()
        if not k.upper().startswith(("ALODBE_", "PYTHON", "PIP_"))
        and k.upper() not in ("VIRTUAL_ENV", "CONDA_PREFIX")
    }


def run_command(args: list[str], root: Path, *, timeout: int = 1800) -> None:
    env = child_env()
    env.update(PIP_CONFIG_FILE=os.devnull, PIP_NO_INPUT="1", PIP_DISABLE_PIP_VERSION_CHECK="1")
    subprocess.run(args, cwd=root, env=env, check=True, timeout=timeout)


def runtime_env(root: Path, receipt: dict, token: str) -> dict[str, str]:
    env = child_env()
    env.update(
        ALODBE_HOST="127.0.0.1",
        ALODBE_PORT=str(receipt["port"]),
        ALODBE_ACCESS_TOKEN=token,
        ALODBE_DATA_DIR=str(root / "var"),
        ALODBE_DB_FILENAME="alodbe.db",
        ALODBE_FRONTEND_DIST=str(root / "frontend" / "dist"),
        ALODBE_LIVE_TRADING="false",
        ALODBE_BINANCE_OBSERVATIONS_APPROVED="false",
        ALODBE_SOLANA_OBSERVATIONS_APPROVED="false",
        ALODBE_BEALOD_AUTO_SCAN="false",
        OMP_NUM_THREADS="1",
        OPENBLAS_NUM_THREADS="1",
        MKL_NUM_THREADS="1",
        NUMBA_NUM_THREADS="1",
    )
    if receipt.get("etre_status_file"):
        env["ALODBE_ETRE_STATUS_FILE"] = receipt["etre_status_file"]
    return env


def request(port: int, route: str, token: str | None = None) -> tuple[int, bytes]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
    try:
        headers = {"Authorization": "Bearer " + token} if token else {}
        conn.request("GET", route, headers=headers)
        response = conn.getresponse()
        raw = response.read(4 * 1024 * 1024 + 1)
        if len(raw) > 4 * 1024 * 1024:
            raise ValueError("SMOKE_RESPONSE_LIMIT")
        return response.status, raw
    finally:
        conn.close()


def python_path(root: Path) -> Path:
    return root / ".venv" / "Scripts" / "python.exe"


def smoke_child() -> None:
    """Run one private test server in this child; close it gracefully."""
    import uvicorn

    from alodbe.config import get_settings
    from alodbe.main import create_app

    settings = get_settings()
    root = SOURCE
    if settings.data_dir.resolve() != root / "var" or settings.live_trading_requested:
        raise RuntimeError("SMOKE_UNSAFE_SETTINGS")
    port = settings.port
    token = settings.access_token
    server = uvicorn.Server(
        uvicorn.Config(create_app(settings), host="127.0.0.1", port=port, log_level="warning")
    )
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        sock.bind(("127.0.0.1", port))
        worker = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        worker.start()
        try:
            deadline = time.monotonic() + 60
            while time.monotonic() < deadline and worker.is_alive():
                try:
                    if request(port, "/api/auth/verify", token)[0] == 204:
                        break
                except OSError:
                    pass
                time.sleep(0.5)
            else:
                raise RuntimeError("SMOKE_BACKEND_NOT_READY")
            if request(port, "/api/dashboard")[0] != 401:
                raise RuntimeError("SMOKE_AUTH_BYPASS")
            code, raw = request(port, "/api/health/ready", token)
            ready = json.loads(raw)
            if (
                code != 200
                or ready["status"] != "ready"
                or Path(ready["database"]["path"]).resolve() != root / "var" / "alodbe.db"
            ):
                raise RuntimeError("SMOKE_DATABASE_IDENTITY_MISMATCH")
            code, raw = request(port, "/api/dashboard", token)
            overview = json.loads(raw)
            if (
                code != 200
                or overview["real_orders_allowed"] is not False
                or len(overview["markets"]) != 6
                or overview["portfolio"]["accounts"]
                or overview["portfolio"]["positions"]
            ):
                raise RuntimeError("SMOKE_PAPER_SAFETY_MISMATCH")
            code, raw = request(port, "/")
            if code != 200 or b"ALODBE" not in raw.upper():
                raise RuntimeError("SMOKE_FRONTEND_MISSING")
        finally:
            server.should_exit = True
            worker.join(20)
            if worker.is_alive():
                raise RuntimeError("SMOKE_BACKEND_SHUTDOWN_FAILED")


def smoke(root: Path, receipt: dict, token: str) -> None:
    check_port(receipt["port"])
    with (root / "install-smoke.log").open("xb") as log:
        subprocess.run(
            [str(python_path(root)), "-I", "-B", str(root / "scripts" / "windows_deploy.py"),
             "smoke-child"],
            cwd=root,
            env=runtime_env(root, receipt, token),
            stdout=log,
            stderr=subprocess.STDOUT,
            check=True,
            timeout=120,
        )
    check_port(receipt["port"])


def install(args: argparse.Namespace) -> None:
    require_windows()
    manifest = verified_manifest(SOURCE, args.commit)
    root = Path(os.path.abspath(args.root))
    no_reparse(root)
    if root.exists() or not root.parent.is_dir() or root.is_relative_to(SOURCE):
        raise ValueError("FRESH_SEPARATE_INSTALL_DIRECTORY_REQUIRED")
    check_port(args.port)
    legacy = None
    if args.legacy_v131:
        legacy = Path(args.legacy_v131).resolve(strict=True)
        if not legacy.is_file():
            raise ValueError("LEGACY_SOURCE_NOT_FILE")
    etre = None
    if args.etre_status_file:
        etre = Path(args.etre_status_file).resolve(strict=True)
        if not etre.is_file():
            raise ValueError("ETRE_STATUS_NOT_FILE")
    required = (12 if args.profile == "full" else 2) * GIB
    if legacy:
        wal = Path(str(legacy) + "-wal")
        required += 2 * (legacy.stat().st_size + (wal.stat().st_size if wal.exists() else 0))
    if shutil.disk_usage(root.parent).free < required:
        raise RuntimeError("INSUFFICIENT_FREE_DISK_FOR_FRESH_INSTALL")
    root.mkdir(exist_ok=False)
    print("NEW_INSTALL_ROOT:", root, flush=True)
    try:
        for name in manifest["files"]:
            rel = PurePosixPath(name)
            target = root.joinpath(*rel.parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(SOURCE.joinpath(*rel.parts), target)
        shutil.copyfile(SOURCE / "release-manifest.json", root / "release-manifest.json")
        verified_manifest(root, args.commit)
        (root / "var").mkdir()
        (root / "secrets").mkdir()
        token = secrets.token_urlsafe(48)
        secret_file = root / "secrets" / "operator.dpapi"
        with secret_file.open("xb") as stream:
            stream.write(dpapi(token.encode("ascii"), protect=True))
        if dpapi(secret_file.read_bytes(), protect=False).decode("ascii") != token:
            raise RuntimeError("TOKEN_STORAGE_VERIFICATION_FAILED")

        venv.EnvBuilder(with_pip=True, clear=False).create(root / ".venv")
        py = str(python_path(root))
        pip = [py, "-I", "-m", "pip", "install"]
        if args.profile == "full":
            run_command(
                pip + ["--index-url", "https://download.pytorch.org/whl/cpu", "torch==2.10.0"], root
            )
            project = str(root / "backend") + "[" + FULL_EXTRAS + "]"
        else:
            project = str(root / "backend")
        run_command(pip + ["--index-url", "https://pypi.org/simple", "-e", project], root)
        run_command([py, "-I", "-m", "pip", "check"], root)
        if args.profile == "full":
            run_command(
                [
                    py, "-I", "-c",
                    "import lightgbm,river,qlib,torch,gymnasium,stable_baselines3,"
                    "vectorbt,nautilus_trader; assert torch.version.cuda is None",
                ],
                root,
                timeout=180,
            )
        if legacy:
            run_command(
                [py, "-I", "-m", "alodbe.data.snapshot_v131", "--source", str(legacy),
                 "--data-dir", str(root / "var")],
                root,
                timeout=3600,
            )
        receipt = {
            "schema": "alodbe.windows_install.v1",
            "commit": manifest["commit"],
            "profile": args.profile,
            "port": args.port,
            "legacy_snapshot_created": legacy is not None,
            "etre_status_file": str(etre) if etre else None,
            "real_orders_allowed": False,
            "auto_start": False,
            "state": "READY",
        }
        smoke(root, receipt, token)
        with (root / RUNTIME).open("x", encoding="utf-8") as stream:
            json.dump(receipt, stream, indent=2)
        print("INSTALL_SMOKE_PASS")
        print("LOCAL_PANEL:", f"http://127.0.0.1:{args.port}")
        print("START_MANUALLY:", root / "scripts" / "start_windows.ps1")
    except BaseException:
        print("INSTALL_FAILED_NEW_DIRECTORY_PRESERVED:", root, file=sys.stderr)
        raise


def load_install() -> tuple[Path, dict, str]:
    require_windows()
    root = SOURCE
    receipt_file = root / RUNTIME
    no_reparse(receipt_file)
    receipt = json.loads(receipt_file.read_text(encoding="utf-8"))
    if (
        receipt["schema"] != "alodbe.windows_install.v1"
        or receipt["state"] != "READY"
        or receipt["real_orders_allowed"] is not False
    ):
        raise ValueError("INSTALL_RECEIPT_NOT_READY")
    verified_manifest(root, receipt["commit"])
    for path in (
        root / "var", root / "var" / "alodbe.db", root / "var" / "alodbe.db-wal",
        root / "var" / "alodbe.db-shm", root / "var" / "history",
        root / "var" / "history" / "v131.sqlite3", python_path(root),
        root / "secrets" / "operator.dpapi",
    ):
        no_reparse(path)
    raw = (root / "secrets" / "operator.dpapi").read_bytes()
    token = dpapi(raw, protect=False).decode("ascii")
    if not re.fullmatch(r"[A-Za-z0-9_-]{32,128}", token):
        raise ValueError("INSTALL_TOKEN_INVALID")
    return root, receipt, token


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    setup = commands.add_parser("install")
    setup.add_argument("--root", required=True)
    setup.add_argument("--commit", required=True)
    setup.add_argument("--port", type=int, default=8710)
    setup.add_argument("--profile", choices=["core", "full"], default="full")
    setup.add_argument("--legacy-v131")
    setup.add_argument("--etre-status-file")
    commands.add_parser("start")
    commands.add_parser("show-token")
    commands.add_parser("smoke-child")
    args = parser.parse_args()
    if args.command == "install":
        install(args)
        return
    if args.command == "smoke-child":
        require_windows()
        smoke_child()
        return
    root, receipt, token = load_install()
    if args.command == "show-token":
        print(token)
        return
    check_port(receipt["port"])
    print("PAPER_ONLY_LOCAL_PANEL:", f"http://127.0.0.1:{receipt['port']}", flush=True)
    # Run in the installed interpreter, not in a nested venv launcher.
    env = runtime_env(root, receipt, token)
    os.environ.clear()
    os.environ.update(env)
    from alodbe.__main__ import main as run_backend

    run_backend()


if __name__ == "__main__":
    main()
