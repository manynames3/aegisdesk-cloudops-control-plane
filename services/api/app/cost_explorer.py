from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

from .settings import Settings


class CostExplorerUnavailable(Exception):
    pass


def get_cost_summary(settings: Settings, store: Any, period_days: int = 7) -> dict[str, Any]:
    if not settings.enable_cost_explorer:
        raise CostExplorerUnavailable("cost_explorer_disabled")
    cache_key = (
        f"cost-summary:v2:{settings.cost_explorer_scope}:"
        f"{settings.cost_explorer_tag_key}:{settings.cost_explorer_tag_value}:{period_days}"
    )
    cached = store.get_cache(cache_key)
    if cached:
        payload = json.loads(cached)
        payload["cache_hit"] = True
        return payload

    payload = _query_cost_explorer(settings, period_days)
    store.set_cache(cache_key, json.dumps(payload), settings.cost_cache_ttl_seconds)
    return payload


def _query_cost_explorer(settings: Settings, period_days: int) -> dict[str, Any]:
    end = datetime.now(UTC).date()
    start = end - timedelta(days=period_days)
    request: dict[str, Any] = {
        "TimePeriod": {"Start": start.isoformat(), "End": end.isoformat()},
        "Granularity": "DAILY",
        "Metrics": ["UnblendedCost"],
        "GroupBy": [{"Type": "DIMENSION", "Key": "SERVICE"}],
    }
    if settings.cost_explorer_scope == "tagged":
        request["Filter"] = {
            "Tags": {
                "Key": settings.cost_explorer_tag_key,
                "Values": [settings.cost_explorer_tag_value],
                "MatchOptions": ["EQUALS"],
            }
        }

    by_service: dict[str, Decimal] = {}
    try:
        client = boto3.client("ce", region_name="us-east-1", config=Config(
            connect_timeout=2, read_timeout=4, retries={"total_max_attempts": 1}
        ))
        # Never present a truncated, malformed or timed-out report as a real total.
        for _ in range(3):
            response = client.get_cost_and_usage(**request)
            if not response.get("ResultsByTime"):
                raise CostExplorerUnavailable("missing_cost_period")
            for result in response["ResultsByTime"]:
                for group in result["Groups"]:
                    service = group["Keys"][0]
                    metric = group["Metrics"]["UnblendedCost"]
                    amount = Decimal(metric["Amount"])
                    if not amount.is_finite() or metric["Unit"] != "USD":
                        raise CostExplorerUnavailable("invalid_cost_metric")
                    by_service[service] = by_service.get(service, Decimal(0)) + amount
            if not response.get("NextPageToken"):
                break
            request["NextPageToken"] = response["NextPageToken"]
        else:
            raise CostExplorerUnavailable("cost_report_too_large")
    except (BotoCoreError, ClientError, KeyError, IndexError, TypeError, InvalidOperation) as exc:
        raise CostExplorerUnavailable("cost_explorer_unavailable") from exc

    total = sum(by_service.values(), Decimal(0))
    largest_service = max(by_service, key=by_service.get, default="No tagged spend returned")
    largest_amount = by_service.get(largest_service, Decimal(0))

    return {
        "period": f"last_{period_days}_days",
        "source": "aws_cost_explorer",
        "scope": settings.cost_explorer_scope,
        "cache_hit": False,
        "cache_ttl_seconds": settings.cost_cache_ttl_seconds,
        "start_date": start.isoformat(),
        "end_date": end.isoformat(),
        "total_usd": round(float(total), 4),
        "largest_driver": largest_service,
        "largest_driver_usd": round(float(largest_amount), 4),
        "recommendation": _recommendation(largest_service, total),
    }


def _recommendation(largest_service: str, total: Decimal) -> str:
    if total == 0:
        return "No tagged AWS spend returned for this window; verify cost allocation tags or widen the scope."
    if "Bedrock" in largest_service:
        return "review model routing, cache repeat prompts, and require approval for high-cost model classes"
    if "CloudFront" in largest_service or "Data Transfer" in largest_service:
        return "review cache hit ratio and static asset expiration policy"
    if "Lambda" in largest_service:
        return "review cold starts, timeout settings, and expensive downstream retries"
    return "review tagged service drivers and compare against the policy and routing audit trail"
