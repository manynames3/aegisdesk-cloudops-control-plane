"""AgentGate's private schema. SQLite for the demo, PostgreSQL for shared workspaces."""

import json
import sqlite3
from contextlib import contextmanager

SCHEMA = """
CREATE TABLE IF NOT EXISTS ag_requests (
  id TEXT PRIMARY KEY, team TEXT NOT NULL, review_id TEXT NOT NULL,
  retry_key TEXT UNIQUE NOT NULL, status TEXT NOT NULL, version INTEGER NOT NULL,
  binding TEXT NOT NULL, payload TEXT NOT NULL, expires BIGINT NOT NULL,
  reviewer TEXT, report TEXT);
CREATE INDEX IF NOT EXISTS ag_queue ON ag_requests(team,status,expires);
CREATE TABLE IF NOT EXISTS ag_reviews (
  team TEXT, review_id TEXT, revision BIGINT, payload TEXT NOT NULL,
  PRIMARY KEY(team,review_id,revision));
CREATE TABLE IF NOT EXISTS ag_events (
  id TEXT PRIMARY KEY, request_id TEXT NOT NULL, team TEXT NOT NULL,
  environment TEXT, at DOUBLE PRECISION NOT NULL, subject TEXT NOT NULL, client TEXT NOT NULL,
  tool TEXT NOT NULL, outcome TEXT NOT NULL, reason TEXT NOT NULL, elapsed_ms INTEGER NOT NULL,
  trace_id TEXT NOT NULL, policy TEXT NOT NULL, resource TEXT);
CREATE TABLE IF NOT EXISTS ag_cursors (
  token TEXT PRIMARY KEY,binding TEXT NOT NULL,at DOUBLE PRECISION,id TEXT,expires DOUBLE PRECISION);
CREATE TABLE IF NOT EXISTS ag_budget (
  bucket TEXT, "window" BIGINT, used INTEGER, PRIMARY KEY(bucket,"window"));
CREATE INDEX IF NOT EXISTS ag_team_time ON ag_events(team,at,id);
CREATE INDEX IF NOT EXISTS ag_request ON ag_events(team,request_id);
"""
V2 = """
CREATE TABLE IF NOT EXISTS ag_retries (
  team TEXT NOT NULL, original TEXT NOT NULL, attempt TEXT PRIMARY KEY, at DOUBLE PRECISION NOT NULL);
CREATE INDEX IF NOT EXISTS ag_original ON ag_retries(team,original);
CREATE TABLE IF NOT EXISTS ag_incidents (
  team TEXT NOT NULL, incident_id TEXT NOT NULL, version INTEGER NOT NULL,
  payload TEXT NOT NULL, PRIMARY KEY(team,incident_id));
"""


V3 = """
CREATE TABLE IF NOT EXISTS ag_access (
    team TEXT NOT NULL, subject TEXT NOT NULL, suspended BOOLEAN NOT NULL,
    cutoff BIGINT NOT NULL, PRIMARY KEY(team,subject));
CREATE INDEX IF NOT EXISTS ag_window ON ag_budget("window");
CREATE INDEX IF NOT EXISTS ag_event_order ON ag_events(at,id);
"""


MIGRATIONS = (SCHEMA, V2, V3)
VERSIONS = frozenset(range(1, len(MIGRATIONS) + 1))


class Postgres:
    def __init__(self, conn):
        self.conn = conn

    def execute(self, sql, params=()):
        # Only static SQL with qmark placeholders, never interpolate caller values.
        return self.conn.execute(sql.replace("?", "%s"), params)

    def runtime_permissions(self):
        # Inspect effective grants without mutating evidence or probing with writes.
        # A rejected operation is not a safe test inside a live transaction.
        return self.execute("""
            WITH expected(rel, ins, upd, del) AS (VALUES
                ('ag_access',    false, false, false),
                ('ag_schema',    false, false, false),
                ('ag_reviews',   false, false, false),
                ('ag_incidents', false, false, false),
                ('ag_events',    true,  false, false),
                ('ag_retries',   true,  false, false),
                ('ag_requests',  true,  true,  false),
                ('ag_cursors',   true,  false, true),
                ('ag_budget',    true,  true,  true)
            )
            SELECT bool_and(
                has_table_privilege(c.oid, 'SELECT')
                AND NOT pg_has_role(c.relowner, 'USAGE')
                AND NOT has_schema_privilege(c.relnamespace, 'CREATE')
                AND NOT has_table_privilege(c.oid, 'TRUNCATE,TRIGGER')
                AND has_table_privilege(c.oid, 'DELETE') = del
                AND CASE WHEN ins THEN has_table_privilege(c.oid, 'INSERT')
                         ELSE NOT has_any_column_privilege(c.oid, 'INSERT') END
                AND CASE WHEN upd THEN has_table_privilege(c.oid, 'UPDATE')
                         ELSE NOT has_any_column_privilege(c.oid, 'UPDATE') END
            ) AS allowed
            FROM expected JOIN pg_class c ON c.oid = rel::regclass
        """).fetchone()["allowed"]

    def get_case(self, team, incident_id):
        row = self.execute(
            "SELECT payload FROM ag_incidents WHERE team=? AND incident_id=?",
            (team, incident_id),
        ).fetchone()
        return json.loads(row["payload"]) if row else None


class Database:
    def __init__(self, dsn=None, *, migrate=True, require_tls=False):
        self.require_tls = require_tls
        self.pool = None
        self.dsn = dsn
        if not dsn:
            from ..store import DemoStore

            self.store = DemoStore()
            self.store._conn.execute("PRAGMA journal_mode=WAL")
        else:
            self.store = self
        with self.connection() as db:
            if not migrate:
                applied = {
                    r["version"] for r in db.execute("SELECT version FROM ag_schema")
                }
                if applied != VERSIONS:
                    raise RuntimeError("run_schema_migration")
                return
            if self.dsn:
                db.execute("SELECT pg_advisory_xact_lock(12405412)")
                # Large indexes may need more than the listener's four seconds.
                db.execute("SET LOCAL statement_timeout = '15min'")
            else:
                db.execute("BEGIN IMMEDIATE")
            db.execute(
                "CREATE TABLE IF NOT EXISTS ag_schema(version INTEGER PRIMARY KEY)"
            )
            applied = {
                r["version"] for r in db.execute("SELECT version FROM ag_schema")
            }
            if applied - VERSIONS:
                raise RuntimeError("newer_gateway_schema")
            for version, script in enumerate(MIGRATIONS, 1):
                if version not in applied:
                    for statement in script.split(";"):
                        if statement.strip():
                            db.execute(statement)
                    db.execute("INSERT INTO ag_schema VALUES (?)", (version,))

    @staticmethod
    def options():
        from psycopg.rows import dict_row

        return {
            "row_factory": dict_row,
            "connect_timeout": 3,
            "tcp_user_timeout": 8000,
            "target_session_attrs": "read-write",
            "options": "-c statement_timeout=4000 -c lock_timeout=2500 -c idle_in_transaction_session_timeout=10000",
        }

    @contextmanager
    def serving(self, size):
        if not self.dsn:
            yield
            return
        from psycopg_pool import ConnectionPool

        # Only long-lived servers start pool threads. CLI jobs and migrations use one-off sessions.
        with ConnectionPool(
            self.dsn,
            kwargs=self.options(),
            min_size=1,
            max_size=size,
            max_waiting=32,
            timeout=2,
            max_idle=60,
            max_lifetime=600,
            check=ConnectionPool.check_connection,
            open=False,
        ) as pool:
            self.pool = pool
            try:
                yield
            finally:
                self.pool = None

    @contextmanager
    def connection(self):
        if self.dsn:
            import psycopg
            from psycopg_pool import PoolTimeout, TooManyRequests

            try:
                session = (
                    self.pool.connection()
                    if self.pool
                    else psycopg.connect(self.dsn, **self.options())
                )
                with session as conn:
                    # libpq can ignore sslmode on local sockets.
                    if self.require_tls and not conn.pgconn.ssl_in_use:
                        raise OSError("database_tls_required")
                    yield Postgres(conn)
            except (psycopg.Error, PoolTimeout, TooManyRequests):
                raise OSError("database_unavailable") from None
        else:
            db = sqlite3.connect(self.store.db_path, timeout=2.5)
            db.row_factory = sqlite3.Row
            try:
                with db:
                    yield db
            finally:
                db.close()

    def begin(self, db, team):
        # Serialize imports, quota checks for pending work, and decisions for one team.
        if self.dsn:
            db.execute("SELECT pg_advisory_xact_lock(12405413,hashtext(?))", (team,))
        else:
            db.execute("BEGIN IMMEDIATE")

    def get_case(self, team, incident_id):
        with self.connection() as db:
            return db.get_case(team, incident_id)

    def ready(self, *, check_runtime_role=False):
        with self.connection() as db:
            if check_runtime_role:
                return isinstance(db, Postgres) and db.runtime_permissions()
            for table in (
                "ag_access",
                "ag_reviews",
                "ag_requests",
                "ag_events",
                "ag_cursors",
                "ag_budget",
                "ag_retries",
                "ag_incidents",
            ):
                db.execute("SELECT 1 FROM " + table + " LIMIT 1")
        return True


def field(db, section, name):
    if isinstance(db, Postgres):
        return f"(payload::jsonb -> '{section}' ->> '{name}')"
    return f"json_extract(payload,'$.{section}.{name}')"


def placeholders(values):
    return ",".join("?" for _ in values)


def take_budget(db, key, window, limit):
    return (
        db.execute(
            """INSERT INTO ag_budget VALUES(?,?,1)
           ON CONFLICT(bucket,"window") DO UPDATE SET used=ag_budget.used+1
           WHERE ag_budget.used < ?""",
            (key, window, limit),
        ).rowcount
        == 1
    )
