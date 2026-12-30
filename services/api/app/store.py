from __future__ import annotations

import json
import os
import sqlite3
import threading
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import boto3
from boto3.dynamodb.conditions import Key
from botocore.exceptions import BotoCoreError, ClientError

from .models import (
    Actor,
    ApprovalRequest,
    ApprovalStatus,
    AuditEvent,
    MetricsSummary,
    ModelRoute,
    Role,
)
from .settings import get_settings


def _quota_window() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%d")


def _quota_key(actor: Actor) -> str:
    return f"{actor.role.value}#{actor.team}#{_quota_window()}"


class StoreMetrics:
    def metrics(self) -> MetricsSummary:
        events, routes = self.events, self.model_routes
        local_model_requests = sum(1 for route in routes if route.provider == "local")
        cloud_model_requests = sum(1 for route in routes if route.provider == "bedrock")
        redactions_total = sum(1 for event in events if event.event_type in {"pii.detected", "secret.detected"})
        denied_actions = sum(1 for event in events if event.event_type in {"policy.denied", "tool.blocked", "quota.denied"})
        tool_calls_total = sum(1 for event in events if event.event_type == "tool.called")
        approvals_pending = sum(1 for approval in self.approvals if approval.status == ApprovalStatus.pending)

        return MetricsSummary(
            requests_total=sum(1 for event in events if event.event_type == "request.received"),
            estimated_spend_usd=round(sum(route.estimated_cost_usd for route in routes), 6),
            local_model_requests=local_model_requests,
            cloud_model_requests=cloud_model_requests,
            redactions_total=redactions_total,
            denied_actions=denied_actions,
            approvals_pending=approvals_pending,
            tool_calls_total=tool_calls_total,
        )


class DemoStore(StoreMetrics):
    def __init__(self, db_path: str | None = None) -> None:
        self.db_path = db_path or os.getenv("AEGISDESK_DB_PATH", "data/aegisdesk.db")
        if self.db_path != ":memory:":
            Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._migrate()

    def _migrate(self) -> None:
        with self._conn:
            self._conn.execute("CREATE TABLE IF NOT EXISTS incident_cases (team TEXT NOT NULL, incident_id TEXT NOT NULL, version INTEGER NOT NULL, payload TEXT NOT NULL, PRIMARY KEY (team, incident_id))")
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS audit_events (
                    event_id TEXT PRIMARY KEY,
                    request_id TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    timestamp TEXT NOT NULL,
                    payload TEXT NOT NULL
                )
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS approvals (
                    approval_id TEXT PRIMARY KEY,
                    status TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    payload TEXT NOT NULL
                )
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS model_routes (
                    route_id TEXT PRIMARY KEY,
                    provider TEXT NOT NULL,
                    payload TEXT NOT NULL
                )
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS quota_counters (
                    quota_key TEXT PRIMARY KEY,
                    role TEXT NOT NULL,
                    team TEXT NOT NULL,
                    window TEXT NOT NULL,
                    count INTEGER NOT NULL
                )
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS cache_entries (
                    cache_key TEXT PRIMARY KEY,
                    expires_at INTEGER NOT NULL,
                    payload TEXT NOT NULL
                )
                """
            )

    @property
    def events(self) -> list[AuditEvent]:
        rows = self._conn.execute(
            "SELECT payload FROM audit_events ORDER BY timestamp ASC, event_id ASC"
        ).fetchall()
        return [AuditEvent.model_validate_json(row["payload"]) for row in rows]

    @property
    def approvals(self) -> list[ApprovalRequest]:
        rows = self._conn.execute("SELECT payload FROM approvals ORDER BY created_at ASC").fetchall()
        return [ApprovalRequest.model_validate_json(row["payload"]) for row in rows]

    @property
    def model_routes(self) -> list[ModelRoute]:
        rows = self._conn.execute("SELECT payload FROM model_routes ORDER BY rowid ASC").fetchall()
        return [ModelRoute.model_validate_json(row["payload"]) for row in rows]

    def add_event(self, event: AuditEvent) -> None:
        with self._lock, self._conn:
            self._insert_event(event)

    def _insert_event(self, event: AuditEvent) -> None:
        self._conn.execute(
            "INSERT INTO audit_events (event_id, request_id, event_type, timestamp, payload) VALUES (?, ?, ?, ?, ?)",
            (event.event_id, event.request_id, event.event_type, event.timestamp.isoformat(), event.model_dump_json()),
        )

    def prune_audit_events(self, retention_days: int) -> int:
        cutoff = datetime.now(UTC) - timedelta(days=max(1, retention_days))
        with self._lock, self._conn:
            cursor = self._conn.execute(
                "DELETE FROM audit_events WHERE timestamp < ?",
                (cutoff.isoformat(),),
            )
        return cursor.rowcount

    def add_route(self, route: ModelRoute) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                """
                INSERT INTO model_routes (route_id, provider, payload)
                VALUES (?, ?, ?)
                """,
                (f"route-{uuid4().hex[:10]}", route.provider, route.model_dump_json()),
            )

    def add_approval(self, approval: ApprovalRequest) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT INTO approvals (approval_id, status, created_at, payload) VALUES (?, ?, ?, ?)",
                (approval.approval_id, approval.status.value, approval.created_at.isoformat(), approval.model_dump_json()),
            )

    def get_approval(self, approval_id: str) -> ApprovalRequest:
        with self._lock:
            row = self._conn.execute("SELECT payload FROM approvals WHERE approval_id = ?", (approval_id,)).fetchone()
        if row is None:
            raise KeyError(approval_id)
        return ApprovalRequest.model_validate_json(row["payload"])

    def save_decision(self, approval: ApprovalRequest, event: AuditEvent) -> None:
        with self._lock, self._conn:
            cursor = self._conn.execute(
                "UPDATE approvals SET status = ?, payload = ? WHERE approval_id = ? AND status = 'pending'",
                (approval.status.value, approval.model_dump_json(), approval.approval_id),
            )
            if cursor.rowcount != 1:
                raise ValueError("approval_already_decided")
            self._insert_event(event)

    def reset(self) -> None:
        with self._lock, self._conn:
            self._conn.execute("DELETE FROM incident_cases")
            self._conn.execute("DELETE FROM audit_events")
            self._conn.execute("DELETE FROM approvals")
            self._conn.execute("DELETE FROM model_routes")
            self._conn.execute("DELETE FROM quota_counters")
            self._conn.execute("DELETE FROM cache_entries")

    def ready(self) -> bool:
        try:
            self._conn.execute("SELECT 1").fetchone()
        except sqlite3.Error:
            return False
        return True

    def get_case(self, team: str, incident_id: str) -> dict | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT payload FROM incident_cases WHERE team = ? AND incident_id = ?", (team, incident_id)
            ).fetchone()
        return json.loads(row["payload"]) if row else None

    def case_page(self, team: str, cursor: str = "", limit: int = 25) -> tuple[list[dict], str | None]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT payload FROM incident_cases WHERE team = ? AND incident_id > ? ORDER BY incident_id LIMIT ?",
                (team, cursor, limit + 1),
            ).fetchall()
        cases = [json.loads(row["payload"]) for row in rows[:limit]]
        return cases, cases[-1]["incident_id"] if len(rows) > limit else None

    def save_case(self, case: dict, expected_version: int) -> None:
        payload = json.dumps(case)
        with self._lock, self._conn:
            if expected_version == 0:
                try:
                    self._conn.execute("INSERT INTO incident_cases VALUES (?, ?, ?, ?)", (case["team"], case["incident_id"], case["version"], payload))
                except sqlite3.IntegrityError as exc:
                    raise ValueError("incident_version_conflict") from exc
            else:
                cursor = self._conn.execute("UPDATE incident_cases SET version = ?, payload = ? WHERE team = ? AND incident_id = ? AND version = ?", (case["version"], payload, case["team"], case["incident_id"], expected_version))
                if cursor.rowcount != 1:
                    raise ValueError("incident_version_conflict")

    def quota_count(self, actor: Actor) -> int:
        with self._lock:
            row = self._conn.execute("SELECT count FROM quota_counters WHERE quota_key = ?", (_quota_key(actor),)).fetchone()
        return int(row["count"]) if row else 0

    def increment_quota(self, actor: Actor, limit: int) -> int | None:
        if limit < 1:
            return None
        key = _quota_key(actor)
        window = _quota_window()
        with self._lock, self._conn:
            cursor = self._conn.execute(
                """
                INSERT INTO quota_counters (quota_key, role, team, window, count)
                VALUES (?, ?, ?, ?, 1)
                ON CONFLICT(quota_key) DO UPDATE SET count = count + 1 WHERE count < ?
                """,
                (key, actor.role.value, actor.team, window, limit),
            )
            if not cursor.rowcount:
                return None
            row = self._conn.execute("SELECT count FROM quota_counters WHERE quota_key = ?", (key,)).fetchone()
        return int(row["count"])

    def get_cache(self, key: str) -> str | None:
        now = int(datetime.now(UTC).timestamp())
        row = self._conn.execute(
            "SELECT payload, expires_at FROM cache_entries WHERE cache_key = ?",
            (key,),
        ).fetchone()
        if not row or int(row["expires_at"]) < now:
            return None
        return str(row["payload"])

    def set_cache(self, key: str, payload: str, ttl_seconds: int) -> None:
        expires_at = int(datetime.now(UTC).timestamp()) + ttl_seconds
        with self._lock, self._conn:
            self._conn.execute(
                """
                INSERT OR REPLACE INTO cache_entries (cache_key, expires_at, payload)
                VALUES (?, ?, ?)
                """,
                (key, expires_at, payload),
            )


class DynamoStore(StoreMetrics):
    def __init__(self, table_name: str | None = None) -> None:
        settings = get_settings()
        self.table_name = table_name or settings.dynamodb_table
        if not self.table_name:
            raise ValueError("dynamodb_table_required")
        self._table = boto3.resource("dynamodb", region_name=settings.aws_region).Table(self.table_name)

    def _query_payloads(self, pk: str) -> list[str]:
        condition = Key("pk").eq(pk)
        if pk == "AUDIT":
            cutoff = datetime.now(UTC) - timedelta(days=max(1, get_settings().audit_retention_days))
            condition &= Key("sk").gte(cutoff.isoformat())
        payloads = []
        args = {"KeyConditionExpression": condition, "ConsistentRead": True}
        while True:
            response = self._table.query(**args)
            payloads.extend(item["payload"] for item in response.get("Items", []))
            if not response.get("LastEvaluatedKey"):
                return payloads
            args["ExclusiveStartKey"] = response["LastEvaluatedKey"]

    def case_page(self, team: str, cursor: str = "", limit: int = 25) -> tuple[list[dict], str | None]:
        pk = f"INCIDENT#{team}"
        args = {"KeyConditionExpression": Key("pk").eq(pk), "ConsistentRead": True, "Limit": limit}
        if cursor:
            args["ExclusiveStartKey"] = {"pk": pk, "sk": cursor}
        response = self._table.query(**args)
        return (
            [json.loads(item["payload"]) for item in response.get("Items", [])],
            response.get("LastEvaluatedKey", {}).get("sk"),
        )

    def get_case(self, team: str, incident_id: str) -> dict | None:
        response = self._table.get_item(Key={"pk": f"INCIDENT#{team}", "sk": incident_id}, ConsistentRead=True)
        return json.loads(response["Item"]["payload"]) if "Item" in response else None

    def save_case(self, case: dict, expected_version: int) -> None:
        args = {"Item": {"pk": f"INCIDENT#{case['team']}", "sk": case["incident_id"], "version": case["version"], "payload": json.dumps(case)}, "ConditionExpression": "attribute_not_exists(pk)" if expected_version == 0 else "#v = :v"}
        if expected_version:
            args.update(ExpressionAttributeNames={"#v": "version"}, ExpressionAttributeValues={":v": expected_version})
        try:
            self._table.put_item(**args)
        except ClientError as exc:
            if exc.response["Error"]["Code"] == "ConditionalCheckFailedException":
                raise ValueError("incident_version_conflict") from exc
            raise

    @property
    def events(self) -> list[AuditEvent]:
        return [AuditEvent.model_validate_json(payload) for payload in self._query_payloads("AUDIT")]

    @property
    def approvals(self) -> list[ApprovalRequest]:
        return [ApprovalRequest.model_validate_json(payload) for payload in self._query_payloads("APPROVAL")]

    @property
    def model_routes(self) -> list[ModelRoute]:
        return [ModelRoute.model_validate_json(payload) for payload in self._query_payloads("ROUTE")]

    def add_event(self, event: AuditEvent) -> None:
        self._table.put_item(Item=self._event_item(event))

    @staticmethod
    def _event_item(event: AuditEvent) -> dict:
        settings = get_settings()
        expires_at = int((event.timestamp + timedelta(days=max(1, settings.audit_retention_days))).timestamp())
        return {
            "pk": "AUDIT",
            "sk": f"{event.timestamp.isoformat()}#{event.event_id}",
            "entity": "audit_event",
            "request_id": event.request_id,
            "event_type": event.event_type,
            "expires_at": Decimal(expires_at),
            "payload": event.model_dump_json(),
        }

    def prune_audit_events(self, retention_days: int) -> int:
        # Reads apply the retention cutoff immediately. DynamoDB TTL handles physical deletion.
        return 0

    def add_route(self, route: ModelRoute) -> None:
        self._table.put_item(
            Item={
                "pk": "ROUTE",
                "sk": f"{datetime.now(UTC).isoformat()}#route-{uuid4().hex[:10]}",
                "entity": "model_route",
                "provider": route.provider,
                "payload": route.model_dump_json(),
            }
        )

    def add_approval(self, approval: ApprovalRequest) -> None:
        self._table.put_item(Item=self._approval_item(approval), ConditionExpression="attribute_not_exists(pk)")

    @staticmethod
    def _approval_item(approval: ApprovalRequest) -> dict:
        return {
            "pk": "APPROVAL",
            "sk": f"{approval.created_at.isoformat()}#{approval.approval_id}",
            "approval_id": approval.approval_id,
            "entity": "approval",
            "status": approval.status.value,
            "payload": approval.model_dump_json(),
        }

    def get_approval(self, approval_id: str) -> ApprovalRequest:
        for approval in self.approvals:
            if approval.approval_id == approval_id:
                return approval
        raise KeyError(approval_id)

    def save_decision(self, approval: ApprovalRequest, event: AuditEvent) -> None:
        try:
            self._table.meta.client.transact_write_items(TransactItems=[
                {"Put": {
                    "TableName": self.table_name,
                    "Item": self._approval_item(approval),
                    "ConditionExpression": "#status = :pending",
                    "ExpressionAttributeNames": {"#status": "status"},
                    "ExpressionAttributeValues": {":pending": "pending"},
                }},
                {"Put": {"TableName": self.table_name, "Item": self._event_item(event)}},
            ])
        except ClientError as exc:
            reasons = exc.response.get("CancellationReasons", [])
            if reasons and reasons[0].get("Code") in {"ConditionalCheckFailed", "TransactionConflict"}:
                raise ValueError("approval_already_decided") from exc
            raise

    def ready(self) -> bool:
        try:
            self._table.load()
            return self._table.table_status in {"ACTIVE", "UPDATING"}
        except (BotoCoreError, ClientError):
            return False

    def quota_count(self, actor: Actor) -> int:
        response = self._table.get_item(Key={"pk": "QUOTA", "sk": _quota_key(actor)}, ConsistentRead=True)
        item = response.get("Item")
        return int(item["count"]) if item else 0

    def increment_quota(self, actor: Actor, limit: int) -> int | None:
        if limit < 1:
            return None
        try:
            response = self._table.update_item(
                Key={"pk": "QUOTA", "sk": _quota_key(actor)},
                UpdateExpression="SET #role = :role, team = :team, #window = :window, expires_at = :ttl ADD #count :one",
                ConditionExpression="attribute_not_exists(#count) OR #count < :limit",
                ExpressionAttributeNames={"#role": "role", "#window": "window", "#count": "count"},
                ExpressionAttributeValues={
                    ":role": actor.role.value, ":team": actor.team, ":window": _quota_window(),
                    ":one": 1, ":limit": limit, ":ttl": int((datetime.now(UTC) + timedelta(days=2)).timestamp()),
                },
                ReturnValues="UPDATED_NEW",
            )
        except ClientError as exc:
            if exc.response["Error"]["Code"] == "ConditionalCheckFailedException":
                return None
            raise
        return int(response["Attributes"]["count"])

    def get_cache(self, key: str) -> str | None:
        response = self._table.get_item(Key={"pk": "CACHE", "sk": key})
        item = response.get("Item")
        now = int(datetime.now(UTC).timestamp())
        if not item or int(item.get("expires_at", 0)) < now:
            return None
        return str(item["payload"])

    def set_cache(self, key: str, payload: str, ttl_seconds: int) -> None:
        expires_at = int(datetime.now(UTC).timestamp()) + ttl_seconds
        self._table.put_item(
            Item={
                "pk": "CACHE",
                "sk": key,
                "entity": "cache_entry",
                "expires_at": Decimal(expires_at),
                "payload": payload,
            }
        )


def create_store():
    settings = get_settings()
    if settings.store_backend == "dynamodb":
        return DynamoStore(settings.dynamodb_table)
    return DemoStore()


def actor_from(user_id: str, role: Role, team: str) -> Actor:
    return Actor(user_id=user_id, role=role, team=team)
