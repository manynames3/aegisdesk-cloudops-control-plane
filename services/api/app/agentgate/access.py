"""Shared admission and emergency access controls. No administrative MCP tools."""

import ipaddress
import time

from .admission import Busy
from .core import Call, digest, require_current
from .database import field, take_budget
from .simulations import Human, event


class AccessUnavailable(OSError):
    pass


def reserve(gw, peer):
    # Only the transport peer is trusted. Proxies must also limit original sources.
    try:
        source = str(ipaddress.ip_address(peer))
    except ValueError:
        source = "unknown"
    try:
        with gw.connection() as db:
            window = db.execute(
                "SELECT floor(extract(epoch FROM statement_timestamp()) / 60)::bigint AS minute"
            ).fetchone()["minute"]
            # Always lock the aggregate before a source. Roll back both on rejection.
            for bucket, limit in (
                ("http", gw.config.http_per_minute),
                ("peer:" + digest(source), gw.config.peer_per_minute),
            ):
                if not take_budget(db, bucket, window, limit):
                    raise Busy
    except OSError:
        raise AccessUnavailable from None


def verify(gw, peer, token, *, reviewer=False):
    if gw.dsn:
        reserve(gw, peer)
    actor = gw.verifier.verify(token, reviewer=reviewer)
    if gw.dsn:
        try:
            with gw.connection() as db:
                require_current(db, actor)
        except OSError:
            raise AccessUnavailable from None
    return actor


def set_access(gw, team, subject, suspend):
    if not gw.dsn or not any(
        g.team == team and g.subject == subject for g in gw.config.identity.grants
    ):
        raise ValueError("unknown_grant")
    hashed = digest(subject)
    with gw.connection() as db:
        gw.begin(db, team)
        now = db.execute(
            "SELECT floor(extract(epoch FROM clock_timestamp()))::bigint AS ts, current_user AS operator"
        ).fetchone()
        # Use a server timestamp. Even after resumption require a fresh token.
        db.execute(
            """INSERT INTO ag_access(team,subject,suspended,cutoff) VALUES(?,?,?,?)
            ON CONFLICT(team,subject) DO UPDATE SET suspended=excluded.suspended,
            cutoff=greatest(ag_access.cutoff,excluded.cutoff)""",
            (team, hashed, suspend, now["ts"]),
        )
        admin = Human(
            subject=digest(now["operator"]),
            team=team,
            role="admin",
            client="operator",
            environments=("dev", "staging", "prod"),
            expires=int(time.time()) + 60,
        )
        call = Call(gw, admin, "access_control")
        call.resource = hashed[:16]
        call.record(db, "suspended" if suspend else "resumed", "operator")
        if suspend:
            rows = db.execute(
                f"""SELECT * FROM ag_requests WHERE team=? AND status IN ('pending','approved')
                 AND ({field(db, "principal", "subject")}=? OR reviewer=?)""",
                (team, subject, hashed[:16]),
            ).fetchall()
            for row in rows:
                db.execute(
                    "UPDATE ag_requests SET status='invalidated',version=version+1 WHERE id=?",
                    (row["id"],),
                )
                event(gw, db, row, admin, "invalidated", "credential_revoked")
