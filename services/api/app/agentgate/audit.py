"""Bounded team and environment scoped keyset pagination."""

import json
import secrets
import time
from typing import Annotated

from pydantic import Field, model_validator

from .core import Blocked, Contract, Environment, Identifier, digest

UnixTime = Annotated[int, Field(ge=0, le=253402300799)]


class Search(Contract):
    from_utc: UnixTime = Field(description="Inclusive Unix seconds")
    to_utc: UnixTime = Field(
        description="Exclusive Unix seconds, at most 24 hours later"
    )
    request_id: Identifier | None = None
    tool: Identifier | None = None
    outcome: Identifier | None = None
    cursor: Identifier | None = None
    limit: int = Field(default=20, ge=1, le=20)

    @model_validator(mode="after")
    def check_range(self):
        if not 0 < self.to_utc - self.from_utc <= 86400:
            raise ValueError("invalid_range")
        return self


class Entry(Contract):
    id: str
    at: float
    request_id: str
    trace_id: str
    subject: str
    client: str
    environment: Environment | None
    resource: str | None
    tool: str
    outcome: str
    reason: str
    policy: str
    elapsed_ms: int


class Page(Contract):
    events: list[Entry]
    next_cursor: str | None


def search(call, args):
    p = call.principal
    binding = digest(
        json.dumps(
            [p.model_dump(mode="json"), args.model_dump(exclude={"cursor"})],
            sort_keys=True,
        )
    )
    filters = [
        "team=?",
        "at>=?",
        "at<?",
        "(environment IS NULL OR environment IN (SELECT value FROM json_each(?)))",
    ]
    values = [p.team, args.from_utc, args.to_utc, json.dumps(p.environments)]
    for key in ("tool", "outcome", "request_id"):
        if getattr(args, key):
            filters.append(key + "=?")
            values.append(getattr(args, key))
    with call.gateway.connection() as db:
        now = time.time()
        if args.cursor:
            after = db.execute(
                "SELECT at,id FROM ag_cursors WHERE token=? AND binding=? AND expires>?",
                (digest(args.cursor), binding, now),
            ).fetchone()
            if not after:
                raise Blocked("invalid_cursor")
            filters.append("(at,id)<(?,?)")
            values.extend(after)
        rows = db.execute(
            "SELECT * FROM ag_events WHERE "
            + " AND ".join(filters)
            + " ORDER BY at DESC,id DESC LIMIT ?",
            [*values, args.limit + 1],
        ).fetchall()
        cursor = None
        if len(rows) > args.limit:
            rows.pop()
            cursor = secrets.token_hex(20)
            db.execute("DELETE FROM ag_cursors WHERE expires<=?", (now,))
            db.execute(
                "INSERT INTO ag_cursors VALUES(?,?,?,?,?)",
                (digest(cursor), binding, rows[-1]["at"], rows[-1]["id"], now + 300),
            )
        return Page(
            events=[Entry(**{k: r[k] for k in Entry.model_fields}) for r in rows],
            next_cursor=cursor,
        )
