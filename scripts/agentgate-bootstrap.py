"""Provision the dedicated gateway environment without touching the stdio venv."""

import hashlib
import subprocess
import sys
import time
from pathlib import Path


def run(python, *args, **kwargs):
    return subprocess.run([str(python), "-I", *args], check=True, **kwargs)


def valid(python):
    try:
        run(
            python,
            "-c",
            "import pip,sys;sys.exit(sys.version_info[:2] != (3,12) or sys.prefix == sys.base_prefix)",
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except (OSError, subprocess.CalledProcessError):
        return False
    return True


def ensure(base):
    if sys.version_info[:2] != (3, 12):
        raise SystemExit("Set AGENTGATE_PYTHON to a working Python 3.12 interpreter.")
    python = base / "bin/python"
    if not valid(python):
        if base.exists():
            # Preserve a partial install instead of reusing or deleting it.
            saved = base.with_name(f"gateway.incomplete-{time.time_ns()}")
            base.rename(saved)
            print(f"Preserved incomplete environment at {saved}", file=sys.stderr)
        run(Path(sys.executable).resolve(), "-m", "venv", base)
        if not valid(python):
            raise SystemExit(
                "Python venv creation failed. Check ensurepip or set AGENTGATE_PYTHON."
            )
    requirements = [
        Path("services/api/requirements.txt"),
        Path("services/mcp-tools/requirements.txt"),
        Path("services/mcp-tools/agentgate-requirements.txt"),
    ]
    revision = hashlib.sha256(
        b"\0".join(p.read_bytes() for p in requirements)
    ).hexdigest()
    stamp = base / "installed"
    if (
        not stamp.exists()
        or stamp.read_text().strip() != revision
        or not valid_imports(python)
    ):
        run(
            python,
            "-m",
            "pip",
            "install",
            "--disable-pip-version-check",
            "-q",
            "-r",
            requirements[0],
            "-r",
            requirements[1],
            "-r",
            requirements[2],
        )
        run(python, "-m", "pip", "check")
        if not valid_imports(python):
            raise SystemExit("AgentGate dependency validation failed.")
        stamp.write_text(revision + "\n")


def valid_imports(python):
    try:
        run(
            python,
            "-c",
            "import importlib.util as u; import sys; sys.exit(any(u.find_spec(m) is None for m in ('mcp','fastapi','opentelemetry','uvicorn','jwt','boto3','pytest','psycopg','psycopg_pool')))",
        )
    except subprocess.CalledProcessError:
        return False
    return True


if __name__ == "__main__":
    ensure(Path(sys.argv[1]))
