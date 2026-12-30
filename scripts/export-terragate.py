"""Operator command. Run with TerraGate's Python and PYTHONPATH, outside MCP."""

import argparse
import asyncio
import hashlib
import json
import os
import tempfile
from datetime import UTC
from pathlib import Path


def generate(sample):
    from app.db.init_db import init_db
    from app.main import app
    from fastapi.testclient import TestClient

    init_db()
    plan = json.loads(sample.read_text())
    with TestClient(app) as client:
        response = client.post(
            "/api/v1/terraform-reviews",
            files={"file": ("fixture.json", json.dumps(plan), "application/json")},
            data={"environment": "dev", "cloud_provider": "aws"},
        )
        response.raise_for_status()
        return response.json()["run_id"]


def export(args):
    from app.auth.dev import get_current_user
    from app.config import get_settings
    from app.db.session import SessionLocal
    from app.routes.terraform_reviews import (
        _get_run_or_404,
        _read_raw_plan,
        _run_detail,
    )
    from app.services.terraform_plan import mask_has_unknown

    settings = get_settings()
    if settings.public_demo_mode or (
        not args.fixture and settings.auth_mode.lower() != "cognito"
    ):
        raise ValueError("private_terragate_identity_required")
    run_id = generate(args.fixture) if args.fixture else args.run
    actor = asyncio.run(
        get_current_user(
            authorization=None
            if args.fixture
            else "Bearer " + os.environ["TERRAGATE_ACCESS_TOKEN"],
            settings=settings,
        )
    )
    if (
        not actor.id
        or not actor.org_id
        or actor.org_id != args.organization
        or actor.org_id == "public-demo"
    ):
        raise ValueError("organization_mismatch")
    with SessionLocal() as db:
        run = _get_run_or_404(db, run_id, user=actor)
        detail = _run_detail(run)
        if (
            run.org_id != actor.org_id
            or not run.completed_at
            or detail.assessment_state != "assessed"
        ):
            raise ValueError("incomplete_review")
        (artifact,) = [
            a.sha256 for a in run.artifacts if a.type == "terraform_plan_raw"
        ]
        # The artifact store verifies the source digest inside TerraGate. Only counts cross the boundary.
        changes = _read_raw_plan(db, run.id)["resource_changes"]
        unknown = sum(
            mask_has_unknown(item.get("change", {}).get("after_unknown"))
            for item in changes
        )
        iam = sum(
            item.get("type", "").startswith("aws_iam_")
            and item["change"]["actions"] != ["no-op"]
            for item in changes
        )
        resources = {}
        findings = []
        for finding in sorted(run.findings, key=lambda f: f.id):
            if finding.source != "deterministic_rule":
                continue
            ref = resources.setdefault(
                finding.resource_address, f"r{len(resources) + 1}"
            )
            for rule in sorted({e.rule_id for e in finding.evidence if e.rule_id}):
                findings.append(
                    {"rule": rule, "severity": finding.severity, "resource": ref}
                )
        snapshot = {
            "schema_version": 1,
            "organization": actor.org_id,
            "review_id": run.id,
            "revision": args.revision,
            "environment": run.environment,
            "artifact_digest": artifact,
            "completed_at": int(run.completed_at.replace(tzinfo=UTC).timestamp()),
            "policy": detail.policy_version,
            "decision": detail.policy_decision,
            "risk": detail.risk_level,
            "unknown_resources": unknown,
            "iam_changes": iam,
            "counts": {
                k: detail.plan_summary[k]
                for k in ("creates", "updates", "deletes", "replacements")
            },
            "findings": findings,
        }
        payload = json.dumps(snapshot, sort_keys=True, separators=(",", ":"))
        args.output.write_text(payload)
        print("snapshot sha256", hashlib.sha256(payload.encode()).hexdigest())


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--run")
    source.add_argument("--fixture", type=Path)
    parser.add_argument("--organization", required=True)
    parser.add_argument("--revision", type=int, default=1)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as root:
        if args.fixture:
            args.fixture = args.fixture.resolve()
            args.output = args.output.resolve()
            os.chdir(root)
            os.environ.update(
                DATABASE_URL=f"sqlite:///{root}/sample.db",
                ARTIFACT_STORAGE_DIR=root,
                AUTH_MODE="dev",
                GITHUB_TOKEN="",
                OPENAI_API_KEY="",
                PUBLIC_DEMO_MODE="false",
            )
        export(args)
