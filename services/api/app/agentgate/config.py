"""Read-only workspace configuration. Secrets are resolved by name at runtime."""

import os
import re
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, model_validator

Name = Annotated[str, Field(pattern="^[a-zA-Z0-9_-]{1,80}$")]
Env = Literal["dev", "staging", "prod"]
Secret = Annotated[str, Field(pattern="^[A-Z][A-Z0-9_]{1,79}$")]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)


class Grant(Strict):
    subject: Name
    client: Name
    team: Name
    environments: tuple[Env, ...] = Field(min_length=1)
    scope: Literal["triage", "audit", "reviewer", "release"]
    label: Name | None = None


class Identity(Strict):
    issuer: str
    jwks_url: str
    reviewer_audience: str
    reviewer_client: Name
    grants: tuple[Grant, ...] = Field(min_length=1)


class Source(Strict):
    kind: Literal["aws", "kubernetes", "github"]
    team: Name
    environment: Env
    endpoint: str
    token_env: Secret | None = None
    target: str = ""
    region: Name = "us-east-1"

    @model_validator(mode="after")
    def validate_source(self):
        if self.kind == "aws":
            if self.token_env:
                raise ValueError("AWS fixtures never accept credentials")
            if urlsplit(self.endpoint).hostname not in (
                "localhost",
                "127.0.0.1",
                "fixtures",
            ):
                raise ValueError("only local AWS simulators are supported")
        elif not self.token_env:
            raise ValueError("connector secret reference required")
        elif self.kind == "github" and not re.fullmatch(
            r"[\w-]+/[\w-][\w.-]*", self.target
        ):
            raise ValueError("expected org/repo")
        elif self.kind == "kubernetes" and not re.fullmatch(
            r"[a-z0-9][a-z0-9-]{0,62}", self.target
        ):
            raise ValueError("expected namespace")
        return self


class Settings(Strict):
    version: Literal[2] = 2
    organization: Name = "local"
    profile: Literal["demo", "sandbox", "self-hosted"] = "demo"
    origin: str = "http://127.0.0.1:9187"
    database_env: Secret | None = None
    identity: Identity | None = None
    sources: dict[Name, Source] = Field(default_factory=dict)
    retention_days: int = Field(default=90, ge=1, le=3650)
    pending_per_subject: int = Field(default=10, ge=1, le=100)
    pending_per_review: int = Field(default=20, ge=1, le=500)
    calls_per_minute: int = Field(default=30, ge=1, le=600)
    team_per_minute: int = Field(default=120, ge=1, le=6000)
    simulation_ttl: int = Field(default=900, ge=60, le=900)

    @model_validator(mode="after")
    def check(self):
        if self.profile == "demo":
            if self.identity or self.database_env:
                raise ValueError("use sandbox for shared storage or OAuth")
        elif not self.identity or not self.database_env:
            raise ValueError("shared profiles require PostgreSQL and OAuth")
        if urlsplit(self.origin).path or self.origin.endswith("/"):
            raise ValueError("origin must have no path")
        urls = [self.origin, *[s.endpoint for s in self.sources.values()]]
        if self.identity:
            i = self.identity
            urls.extend([i.issuer, i.jwks_url])
            if not i.reviewer_audience or i.reviewer_audience == self.origin + "/mcp":
                raise ValueError("separate audiences required")
            if len({(g.client, g.subject) for g in i.grants}) != len(i.grants):
                raise ValueError("ambiguous grant")
            if any(
                (g.client == i.reviewer_client) != (g.scope == "reviewer")
                for g in i.grants
            ):
                raise ValueError("reviewer client is reserved")
        for url in urls:
            u = urlsplit(url)
            if any(c.isspace() or c in ";\\'" for c in url):
                raise ValueError("invalid URL character")
            if (
                not u.hostname
                or u.username is not None
                or u.query
                or u.fragment
                or u.port == 0
            ):
                raise ValueError("invalid endpoint")
            if self.profile == "self-hosted":
                if u.scheme != "https":
                    raise ValueError("HTTPS required")
            elif u.scheme != "http" or u.hostname not in {
                "localhost",
                "127.0.0.1",
                "keycloak",
                "fixtures",
            }:
                raise ValueError("only local endpoints allowed")
        return self

    def dsn(self):
        if not self.database_env:
            return None
        value = os.getenv(self.database_env)
        if not value:
            raise RuntimeError("missing_database_secret")
        if self.profile == "self-hosted":
            from psycopg.conninfo import conninfo_to_dict

            if conninfo_to_dict(value).get("sslmode") != "verify-full":
                raise RuntimeError("verified_postgres_tls_required")
        return value


def load():
    path = os.getenv("AGENTGATE_CONFIG")
    raw = os.getenv("AGENTGATE_CONFIG_JSON")
    if raw is not None:
        settings = Settings.model_validate_json(raw)
    elif path:
        settings = Settings.model_validate_json(Path(path).read_bytes())
    else:
        settings = Settings()
    expected = os.getenv("AGENTGATE_REQUIRED_ORIGIN")
    if expected and (settings.profile != "self-hosted" or settings.origin != expected):
        raise RuntimeError("invalid_deployment_origin")
    if os.getenv("AGENTGATE_CONTAINER") == "1" and settings.profile == "demo":
        raise RuntimeError("demo_requires_loopback")
    return settings
