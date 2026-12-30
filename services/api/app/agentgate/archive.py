"""Offline operator job. Never give the listener this key or the archive mount."""

import argparse
import hashlib
import hmac
import json
import os
import tempfile
import time
from pathlib import Path

from .audit import Entry
from .config import load
from .database import Database


def signature(key):
    if len(key) != 32:
        raise ValueError("expected a 32-byte binary archive key")
    return hmac.new(key, b"agentgate-audit-v1\0", hashlib.sha256)


def seal(destination, key, organization, rows):
    mac = signature(key)
    with tempfile.TemporaryDirectory(dir=destination.parent) as staging:
        temp = Path(staging) / "events"
        with temp.open("xb") as output:

            def emit(record):
                line = (
                    json.dumps(
                        record, allow_nan=False, sort_keys=True, separators=(",", ":")
                    ).encode()
                    + b"\n"
                )
                mac.update(line)
                output.write(line)

            emit(
                {
                    "format": "agentgate-audit-v1",
                    "organization": organization,
                    "captured_at": int(time.time()),
                }
            )
            count = 0
            for row in rows:
                values = dict(row)
                team = values.pop("team")
                emit({"team": team, "event": Entry.model_validate(values).model_dump()})
                count += 1
            emit({"events": count})
            output.flush()
            os.fsync(output.fileno())
        # An atomic, exclusive publish. Never replace a prior snapshot.
        temp.chmod(0o400)
        os.link(temp, destination)
        directory = os.open(destination.parent, os.O_RDONLY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    return mac.hexdigest()


def verify(path, key, receipt):
    mac = signature(key)
    with path.open("rb") as source:
        for block in iter(lambda: source.read(65536), b""):
            mac.update(block)
    if not hmac.compare_digest(mac.hexdigest(), receipt):
        raise ValueError("audit archive integrity failure")


def export(path, key):
    settings = load()
    if settings.profile == "demo":
        raise ValueError("PostgreSQL required")
    database = Database(
        settings.dsn(), migrate=False, require_tls=settings.profile == "self-hosted"
    )
    with database.connection() as db:
        db.execute("SET TRANSACTION READ ONLY")
        with db.conn.cursor(name="audit_snapshot") as rows:
            rows.execute("""SELECT id,request_id,team,environment,at,subject,client,
                           tool,outcome,reason,elapsed_ms,trace_id,policy,resource
                           FROM ag_events ORDER BY at,id""")
            return seal(path, key, settings.organization, rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("operation", choices=["export", "verify"])
    parser.add_argument("path", type=Path)
    parser.add_argument("--key-file", type=Path, required=True)
    parser.add_argument("--receipt")
    args = parser.parse_args()
    try:
        key = args.key_file.read_bytes()
        if args.operation == "export" and args.receipt is None:
            print(export(args.path, key))
        elif args.operation == "verify" and args.receipt:
            verify(args.path, key, args.receipt)
            print("Verified audit snapshot")
        else:
            parser.error("Only verification requires --receipt")
    except (ValueError, OSError, RuntimeError):
        raise SystemExit(
            "Archive operation failed. Check the input, grants, destination and receipt."
        ) from None
