"""Disposable kind acceptance test. Never use a user's current cluster or credentials."""

import base64
import hashlib
import json
import os
import secrets
import socket
import subprocess
import tempfile
import time
from pathlib import Path

HA = os.environ.get("AGENTGATE_HA") == "1"
IMAGE = "agentgate-local:2"
PG = "postgres:17-alpine"
KC = "quay.io/keycloak/keycloak:26.4.7"
HOST = "gateway.example.test"
ISSUER = "https://login.default.svc:8443/realms/agentgate"


def run(*args, data=None):
    return subprocess.run(
        args, input=data, text=True, stdout=subprocess.PIPE, check=True, timeout=360
    ).stdout.strip()


def k(*args, data=None):
    return run("kubectl", *args, data=data)


def create(kind, name, **spec):
    obj = {"apiVersion": "v1", "kind": kind, "metadata": {"name": name}, **spec}
    k("create", "-f", "-", data=json.dumps(obj))


def secret(name, values):
    create("Secret", name, stringData=values)


def service(name, port, app):
    create("Service", name, spec={"selector": {"app": app}, "ports": [{"port": port}]})


def control_plane():
    # Keep the fixture services and traffic generator off the workers under test.
    return k("config", "current-context").removeprefix("kind-") + "-control-plane"


def pod(name, image, env=None, mounts=None, **options):
    volumes = []
    paths = []
    for index, (directory, source) in enumerate((mounts or {}).items()):
        volume = f"vol{index}"
        volumes.append({"name": volume, "secret": {"secretName": source}})
        paths.append({"name": volume, "mountPath": directory, "readOnly": True})
    container = {
        "name": "test",
        "image": image,
        "imagePullPolicy": "Never",
        "volumeMounts": paths,
        "env": [{"name": key, "value": value} for key, value in (env or {}).items()],
        **options,
    }
    create(
        "Pod",
        name,
        metadata={"name": name, "labels": {"app": name}},
        spec={
            "containers": [container],
            "nodeName": control_plane(),
            "volumes": volumes,
            "restartPolicy": "Never",
            "automountServiceAccountToken": False,
        },
    )


def wait(name, condition="Ready"):
    k("wait", "--timeout=120s", "--for=condition=" + condition, "pod/" + name)


def primary():
    return k(
        "get",
        "cluster.postgresql.cnpg.io",
        "gate-db",
        "-o",
        "jsonpath={.status.currentPrimary}",
    )


def sql(query, server="primary"):
    return k(
        "exec",
        "-i",
        *([primary(), "-c", "postgres"] if HA else [server]),
        "--",
        "psql",
        "-v",
        "ON_ERROR_STOP=1",
        "-Atq",
        "-U",
        "postgres",
        *(["-d", "agentgate"] if HA else []),
        data=query,
    )


def tls(directory, host):
    key, crt = directory / "server.key", directory / "server.crt"
    subprocess.run(
        [
            "openssl",
            "req",
            "-x509",
            "-nodes",
            "-newkey",
            "rsa:2048",
            "-days",
            "1",
            "-subj",
            "/CN=" + host,
            "-addext",
            "subjectAltName=DNS:" + host,
            "-keyout",
            key,
            "-out",
            crt,
        ],
        check=True,
        stderr=subprocess.DEVNULL,
    )
    secret(
        host.split(".")[0] + "-tls",
        {"server.crt": crt.read_text(), "server.key": key.read_text()},
    )
    return crt.read_text()


def database():
    service("db", 5432, "primary")
    secret("db-bootstrap", {"POSTGRES_PASSWORD": secrets.token_urlsafe()})
    pod(
        "primary",
        PG,
        mounts={"/tls": "db-tls"},
        envFrom=[{"secretRef": {"name": "db-bootstrap"}}],
        command=[
            "sh",
            "-ec",
            """cp /tls/server.key /tmp/db.key
chown postgres /tmp/db.key
chmod 600 /tmp/db.key
mkdir /tmp/archive
chown postgres /tmp/archive
exec docker-entrypoint.sh postgres -c archive_mode=on -c 'archive_command=cp %p /tmp/archive/%f' -c ssl=on -c ssl_cert_file=/tls/server.crt -c ssl_key_file=/tmp/db.key""",
        ],
        readinessProbe={
            "exec": {"command": ["pg_isready", "-U", "postgres", "-h", "127.0.0.1"]},
            "periodSeconds": 2,
        },
    )


def identity(home):
    realm = json.loads((home / "realm.json").read_text())
    realm["accessTokenLifespan"] = 600
    for client in realm["clients"]:
        for mapping in client["protocolMappers"]:
            if client["serviceAccountsEnabled"]:
                mapping["config"]["included.custom.audience"] = (
                    "https://" + HOST + "/mcp"
                )
    secret("test-realm", {"agentgate-realm.json": json.dumps(realm)})
    service("login", 8443, "login")
    pod(
        "login",
        KC,
        {
            "KC_HOSTNAME": "https://login.default.svc:8443",
            "KC_HTTPS_CERTIFICATE_FILE": "/tls/server.crt",
            "KC_HTTPS_CERTIFICATE_KEY_FILE": "/tls/server.key",
            "JAVA_OPTS_KC_HEAP": "-Xms64m -Xmx384m",
        },
        {"/tls": "login-tls", "/opt/keycloak/data/import": "test-realm"},
        args=["start-dev", "--import-realm"],
        readinessProbe={
            "httpGet": {
                "path": "/realms/agentgate/.well-known/openid-configuration",
                "scheme": "HTTPS",
                "port": 8443,
            },
            "periodSeconds": 3,
        },
    )


def access():
    k("create", "namespace", "shop")
    k("create", "serviceaccount", "reader")
    k(
        "-n",
        "shop",
        "create",
        "role",
        "view-evidence",
        "--verb=list",
        "--resource=pods,events,deployments.apps",
    )
    k(
        "-n",
        "shop",
        "create",
        "rolebinding",
        "evidence",
        "--role=view-evidence",
        "--serviceaccount=default:reader",
    )
    # One deliberately unready container. The reader has no secret access.
    k(
        "-n",
        "shop",
        "create",
        "deployment",
        "checkout",
        "--image=" + IMAGE,
        "--",
        "python",
        "-c",
        "import time; time.sleep(900)",
    )
    k(
        "-n",
        "shop",
        "patch",
        "deployment",
        "checkout",
        "--type=json",
        "-p",
        json.dumps(
            [
                {
                    "op": "add",
                    "path": "/spec/template/spec/nodeName",
                    "value": control_plane(),
                },
                {
                    "op": "replace",
                    "path": "/spec/strategy",
                    "value": {"type": "Recreate"},
                },
                {
                    "op": "add",
                    "path": "/spec/template/spec/containers/0/readinessProbe",
                    "value": {"tcpSocket": {"port": 6599}, "periodSeconds": 2},
                },
            ]
        ),
    )
    permissions = k(
        "auth",
        "can-i",
        "--list",
        "--as=system:serviceaccount:default:reader",
        "-n",
        "shop",
    )
    assert "deployments.apps" in permissions and "secrets " not in permissions


def settings(home):
    cfg = json.loads(Path("ops/agentgate/self-hosted.example.json").read_text())
    grants = json.loads((home / "config.json").read_text())["identity"]["grants"]
    cfg["identity"].update(
        issuer=ISSUER,
        jwks_url=ISSUER + "/protocol/openid-connect/certs",
        private_ca=True,
        grants=grants,
    )
    cfg.update(calls_per_minute=600, team_per_minute=1200, pool_size=4)
    common = {"team": "payments", "environment": "dev"}
    cfg["sources"] = {
        "shop": {
            **common,
            "kind": "kubernetes",
            "target": "shop",
            "in_cluster": True,
            "endpoint": "https://kubernetes.default.svc",
        },
        "repo": {
            **common,
            "kind": "github",
            "public_repository": True,
            "endpoint": "https://api.github.com",
            "target": "manynames3/aegisdesk-cloudops-control-plane",
        },
    }
    owner, app, archive = (secrets.token_urlsafe() for _ in range(3))
    host = "gate-db-rw.default.svc/agentgate" if HA else "db.default.svc/postgres"
    operation = "ALTER" if HA else "CREATE"
    sql(f"""{operation} ROLE owner_ag LOGIN PASSWORD '{owner}';
    CREATE ROLE app_ag LOGIN PASSWORD '{app}';
    CREATE ROLE archive_ag LOGIN PASSWORD '{archive}';
    GRANT CONNECT ON DATABASE {host.split("/")[1]} TO app_ag, archive_ag;
    GRANT CREATE ON SCHEMA public TO owner_ag;""")
    for role, password in [
        ("owner_ag", owner),
        ("app_ag", app),
        ("archive_ag", archive),
    ]:
        secret(
            role.replace("_", "-"),
            {
                "AGENTGATE_CONFIG_JSON": json.dumps(cfg),
                "AGENTGATE_DATABASE_URL": f"postgresql://{role}:{password}@{host}?sslmode=verify-full&sslrootcert=/var/run/agentgate/trust/ca.crt",
            },
        )
    pod(
        "migrate",
        IMAGE,
        mounts={"/var/run/agentgate/trust": "trust-secret"},
        envFrom=[{"secretRef": {"name": "owner-ag"}}],
        command=["python", "-m", "app.agentgate.ops", "migrate"],
    )
    k(
        "wait",
        "--for=jsonpath={.status.phase}=Succeeded",
        "pod/migrate",
        "--timeout=30s",
    )
    k("delete", "pod/migrate", "secret/owner-ag")
    sql("""GRANT USAGE ON SCHEMA public TO app_ag,archive_ag;
        GRANT SELECT ON ag_schema,ag_events TO archive_ag;
        GRANT SELECT ON ag_access,ag_schema,ag_events,ag_retries,ag_requests,ag_cursors,
            ag_budget,ag_reviews,ag_incidents TO app_ag;
        GRANT INSERT ON ag_events,ag_retries,ag_requests,ag_cursors,ag_budget TO app_ag;
        GRANT UPDATE ON ag_requests,ag_budget TO app_ag;
        GRANT DELETE ON ag_cursors,ag_budget TO app_ag;""")
    assert sql("SELECT has_table_privilege('app_ag','ag_events','delete')") == "f"


def network():
    def pods(labels):
        return {"podSelector": {"matchLabels": labels}}

    def destination(peer, port):
        return {"to": [peer], "ports": [{"protocol": "TCP", "port": port}]}

    def address(ip, port):
        return destination({"ipBlock": {"cidr": ip + "/32"}}, port)

    dns = destination(
        {
            **pods({"k8s-app": "kube-dns"}),
            "namespaceSelector": {
                "matchLabels": {"kubernetes.io/metadata.name": "kube-system"}
            },
        },
        53,
    )
    dns["ports"].append({"protocol": "UDP", "port": 53})
    api = k("get", "service", "kubernetes", "-o", "jsonpath={.spec.clusterIP}")
    node = k(
        "get",
        "node",
        control_plane(),
        "-o",
        'jsonpath={.status.addresses[?(@.type=="InternalIP")].address}',
    )
    egress = [
        dns,
        destination(pods({"app": "login"}), 8443),
        address(api, 443),
        address(node, 6443),
    ]
    labels = (
        [{"cnpg.io/cluster": "gate-db"}]
        if HA
        else [{"app": "primary"}, {"app": "replica"}]
    )
    egress.extend(destination(pods(label), 5432) for label in labels)
    if os.getenv("AGENTGATE_PUBLIC_PR"):
        egress.extend(
            address(ip, 443) for ip in socket.gethostbyname_ex("api.github.com")[2]
        )
    return {"ingressPeers": [pods({"app": "probe"})], "egress": egress}


def install():
    run(
        "helm",
        "install",
        "gate",
        "infra/helm/agentgate",
        "-f",
        "-",
        "--wait",
        "--timeout",
        "120s",
        "--set",
        "image="
        + IMAGE
        + ",existingSecret=app-ag,origin=https://"
        + HOST
        + ",workloadServiceAccount=reader,trustConfigMap=trust",
        data=json.dumps({"network": network()}),
    )
    k("rollout", "status", "deployment/gate", "--timeout=90s")


def verify_database_grants():
    # Probe a pod directly so losing readiness does not hide the status behind kube-proxy.
    pod_name = k(
        "get",
        "pods",
        "-l",
        "app.kubernetes.io/instance=gate",
        "-o",
        "jsonpath={.items[0].metadata.name}",
    )

    def readiness():
        return k(
            "exec",
            "-i",
            pod_name,
            "--",
            "python",
            "-",
            HOST,
            data="""
import http.client
import sys
client = http.client.HTTPConnection("127.0.0.1", 9187, timeout=5)
client.request("GET", "/readyz", headers={"Host": sys.argv[1]})
print(client.getresponse().status)
""",
        )

    assert readiness() == "200"
    for change, restore in [
        (
            "REVOKE INSERT ON ag_events FROM app_ag",
            "GRANT INSERT ON ag_events TO app_ag",
        ),
        (
            "GRANT UPDATE ON ag_access TO app_ag",
            "REVOKE UPDATE ON ag_access FROM app_ag",
        ),
        (
            "GRANT DELETE ON ag_events TO app_ag",
            "REVOKE DELETE ON ag_events FROM app_ag",
        ),
        (
            "GRANT UPDATE(payload) ON ag_reviews TO app_ag",
            "REVOKE UPDATE(payload) ON ag_reviews FROM app_ag",
        ),
        (
            "GRANT TRUNCATE ON ag_retries TO app_ag",
            "REVOKE TRUNCATE ON ag_retries FROM app_ag",
        ),
        (
            "GRANT CREATE ON SCHEMA public TO app_ag",
            "REVOKE CREATE ON SCHEMA public FROM app_ag",
        ),
    ]:
        sql(change)
        try:
            assert readiness() == "503", change
        finally:
            sql(restore)
        assert readiness() == "200", restore
    k(
        "wait",
        "pod",
        "-l",
        "app.kubernetes.io/instance=gate",
        "--for=condition=Ready",
        "--timeout=30s",
    )
    print("Runtime database grant checks failed closed and recovered", flush=True)


def client_run(mode, *args):
    return k(
        "exec",
        "-i",
        "probe",
        "--",
        "python",
        "-",
        mode,
        *args,
        data=Path("evals/agentgate/traffic.py").read_text(),
    )


def gateway_workers():
    replicas = json.loads(
        k("get", "pods", "-l", "app.kubernetes.io/instance=gate", "-o", "json")
    )["items"]
    return {
        item["spec"]["nodeName"]
        for item in replicas
        if not item["metadata"].get("deletionTimestamp")
        and any(
            c["type"] == "Ready" and c["status"] == "True"
            for c in item["status"].get("conditions", [])
        )
    }


def snapshot():
    # Separate login and key. No access to request payloads, no write grants.
    assert sql("SELECT has_table_privilege('archive_ag','ag_requests','select')") == "f"
    create(
        "Secret",
        "archive-key",
        data={"key": base64.b64encode(secrets.token_bytes(32)).decode()},
    )
    pod(
        "export",
        IMAGE,
        mounts={"/var/run/agentgate/trust": "trust-secret", "/sign": "archive-key"},
        envFrom=[{"secretRef": {"name": "archive-ag"}}],
        command=[
            "sh",
            "-ec",
            """
python -m app.agentgate.archive export /tmp/audit --key-file /sign/key
cat /tmp/audit
""",
        ],
    )
    k("wait", "--for=jsonpath={.status.phase}=Succeeded", "pod/export", "--timeout=40s")
    # Only synthetic records in this test. Keep the receipt outside the exporter,
    # destroy its login mount and verify the snapshot in a second pod without a DSN.
    receipt, _, content = k("logs", "export").partition("\n")
    assert len(receipt) == 64 and len(content.splitlines()) > 2
    k("delete", "pod/export", "secret/archive-ag")
    pod(
        "verify",
        IMAGE,
        mounts={"/sign": "archive-key"},
        command=["sh", "-ec", "sleep 90"],
    )
    wait("verify")
    result = k(
        "exec",
        "-i",
        "verify",
        "--",
        "python",
        "-m",
        "app.agentgate.archive",
        "verify",
        "/dev/stdin",
        "--key-file",
        "/sign/key",
        "--receipt",
        receipt,
        data=content + "\n",
    )
    assert result == "Verified audit snapshot"
    k("delete", "pod/verify", "secret/archive-key", "--wait=false")
    print("Audit export verified with independent read-only role and isolated key")


def isolation():
    def ip(name):
        return k("get", "pod", name, "-o", "jsonpath={.status.podIP}")

    def reachable(source, target, port):
        return (
            k(
                "exec",
                "-i",
                source,
                "--",
                "python",
                "-",
                target,
                str(port),
                data="""
import socket, sys
with socket.socket() as sock:
    sock.settimeout(2)
    print(sock.connect_ex((sys.argv[1],int(sys.argv[2]))) == 0)
""",
            )
            == "True"
        )

    pod("outside", IMAGE, command=["python", "-c", "import time; time.sleep(300)"])
    wait("outside")
    names = k(
        "get",
        "pods",
        "-l",
        "app.kubernetes.io/instance=gate",
        "-o",
        "jsonpath={.items[*].metadata.name}",
    ).split()
    assert len(names) == 2
    assert reachable("outside", ip("probe"), 8099)
    for name in names:
        assert reachable("probe", ip(name), 9187)
        assert not reachable("outside", ip(name), 9187)
        assert not reachable(name, ip("probe"), 8099)
    print("Both replicas enforced ingress and egress isolation")
    return [ip(n) for n in names]


def limits(targets):
    source = k("get", "pod", "probe", "-o", "jsonpath={.status.podIP}")
    peer = "peer:" + hashlib.sha256(source.encode()).hexdigest()
    for bucket, ceiling in (("http", 1200), (peer, 600)):
        # Bound this rehearsal to the disposable cluster. Prime the remaining capacity
        # in the current window and avoid crossing a minute boundary during the requests.
        if int(sql("SELECT extract(second FROM clock_timestamp())::int")) >= 53:
            time.sleep(8)
        sql(f"""INSERT INTO ag_budget VALUES ('{bucket}',floor(extract(epoch FROM now())/60),{ceiling - 2})
              ON CONFLICT(bucket,"window") DO UPDATE SET used=excluded.used""")
        print(client_run("limits", *targets))
        assert sql(f"SELECT max(used) FROM ag_budget WHERE bucket='{bucket}'") == str(
            ceiling
        )
        if bucket == "http":
            # Make room only for the peer drill. Do not reset the peer's limit.
            sql("DELETE FROM ag_budget WHERE bucket='http'")
    time.sleep(
        61 - int(sql("SELECT floor(extract(second FROM clock_timestamp()))::int"))
    )
    client_run("check")
    print(
        "Aggregate and direct-peer budgets shared across replicas, recovery verified after natural window rollover"
    )


def automatic_failover():
    cluster = os.environ["AGENTGATE_KIND_NAME"]
    old = primary()
    node = k("get", "pod", old, "-o", "jsonpath={.spec.nodeName}")
    if node not in {cluster + "-worker" + n for n in ("", "2", "3")}:
        raise SystemExit("Refusing to stop a non-test worker")
    if (
        run(
            "docker",
            "inspect",
            "-f",
            '{{index .Config.Labels "io.x-k8s.kind.cluster"}}',
            node,
        )
        != cluster
    ):
        raise SystemExit("Worker ownership mismatch")
    assert (
        sql(
            "SELECT count(*) FROM pg_stat_replication WHERE sync_state IN ('sync','quorum')"
        )
        == "2"
    )
    before = set(sql("SELECT id FROM ag_events").split())
    assert before
    started = time.monotonic()
    run("docker", "kill", node)
    try:
        while time.monotonic() - started < 180:
            time.sleep(3)
            new = primary()
            if new and old != new and gateway_workers() - {node}:
                try:
                    client_run("check")
                    if sql("SELECT pg_is_in_recovery()") == "f":
                        break
                except subprocess.CalledProcessError:
                    continue
        else:
            raise RuntimeError("automatic failover exceeded 180 seconds")
        after = set(sql("SELECT id FROM ag_events").split())
        assert before < after
        elapsed = time.monotonic() - started
        assert elapsed < 180
        print(
            "Automatic failover",
            old,
            "to",
            new,
            "in",
            round(elapsed, 1),
            "s preserved",
            len(before),
            "events",
        )
    finally:
        run("docker", "start", node)
    k("wait", "--for=condition=Ready", "node/" + node, "--timeout=120s")
    k(
        "wait",
        "--for=condition=Ready",
        "cluster.postgresql.cnpg.io/gate-db",
        "--timeout=240s",
    )
    assert primary() == new
    assert (
        sql("SELECT count(*) FROM pg_stat_replication WHERE state='streaming'") == "2"
    )
    print("Former primary rejoined as standby")


def exercise(home):
    from concurrent.futures import ThreadPoolExecutor

    secret("client", {"triage": (home / "triage").read_text()})
    pod(
        "probe",
        IMAGE,
        mounts={"/client": "client", "/trust": "trust-secret"},
        command=["python", "-m", "http.server", "8099", "--directory", "/tmp"],
    )
    wait("probe")
    targets = isolation()
    limits(targets)
    print(
        client_run("check", *os.getenv("AGENTGATE_PUBLIC_PR", "").split()), flush=True
    )
    snapshot()
    original = gateway_workers()
    assert len(original) == 2 and control_plane() not in original
    zones = {
        k(
            "get",
            "node",
            node,
            "-o",
            "jsonpath={.metadata.labels.topology\\.kubernetes\\.io/zone}",
        )
        for node in original
    }
    assert len(zones) == 2 and "" not in zones
    print("Verified ready replicas on two distinct workers and zone labels", flush=True)
    if HA:
        automatic_failover()
        return

    def successes():
        return int(
            sql(
                "SELECT count(*) FROM ag_events WHERE outcome='allowed' AND tool='k8s_workload_health'"
            )
        )

    baseline = successes()
    with ThreadPoolExecutor(max_workers=1) as pool:
        ongoing = pool.submit(client_run, "load")
        time.sleep(12)
        victim = min(original)
        k(
            "drain",
            victim,
            "--ignore-daemonsets",
            "--delete-emptydir-data",
            "--timeout=60s",
        )
        k("rollout", "status", "deployment/gate", "--timeout=90s")
        assert gateway_workers() == original - {victim}
        assert (
            k("get", "deployment", "gate", "-o", "jsonpath={.status.readyReplicas}")
            == "2"
        )
        assert not ongoing.done(), "Worker drain outlasted traffic"
        report = json.loads(ongoing.result())
        print("MCP load", report, flush=True)
        assert successes() - baseline == report["successes"]
    k("uncordon", victim)
    # Roll out a benign settings change and roll back the actual Helm revision.
    run(
        "helm",
        "upgrade",
        "gate",
        "infra/helm/agentgate",
        "--reuse-values",
        "--set-string",
        "resources.requests.cpu=125m",
        "--wait",
        "--timeout",
        "120s",
    )
    cpu = "jsonpath={.spec.template.spec.containers[0].resources.requests.cpu}"
    assert k("get", "deployment", "gate", "-o", cpu) == "125m"
    client_run("check")
    run("helm", "rollback", "gate", "1", "--wait", "--timeout", "120s")
    assert k("get", "deployment", "gate", "-o", cpu) == "100m"
    client_run("check")
    k("rollout", "status", "deployment/gate", "--timeout=90s")
    assert gateway_workers() == original
    print(
        "Worker drain, rescheduling, rolling upgrade and Helm rollback passed",
        flush=True,
    )
    failover()


def until(condition, description):
    deadline = time.monotonic() + 50
    while not condition():
        if time.monotonic() > deadline:
            raise RuntimeError(description)
        time.sleep(1)


def point_in_time_restore():
    # Independent data directory, no Service and no replication connection after backup.
    pod(
        "restore",
        PG,
        mounts={"/tls": "db-tls"},
        envFrom=[{"secretRef": {"name": "replica-auth"}}],
        command=["sh", "-ec", "sleep 600"],
    )
    wait("restore")
    k(
        "exec",
        "restore",
        "--",
        "sh",
        "-ec",
        """
mkdir /tmp/archive
chown postgres "$PGDATA" /tmp/archive
chmod 700 "$PGDATA"
gosu postgres pg_basebackup -d "host=db.default.svc user=standby sslmode=verify-full sslrootcert=/tls/server.crt" -D "$PGDATA" -X stream -c fast
gosu postgres pg_verifybackup "$PGDATA"
""",
    )
    client_run("check")
    events = sql("SELECT id FROM ag_events ORDER BY id")
    sql("SELECT pg_create_restore_point('agentgate_checkpoint')")
    client_run("check")
    assert sql("SELECT id FROM ag_events ORDER BY id") != events
    segment = sql("SELECT pg_walfile_name(pg_switch_wal())")
    until(
        lambda: (
            sql(f"SELECT last_archived_wal >= '{segment}' FROM pg_stat_archiver") == "t"
        ),
        "WAL not archived",
    )
    with tempfile.TemporaryFile() as wal:
        subprocess.run(
            [
                "kubectl",
                "exec",
                "primary",
                "--",
                "tar",
                "czf",
                "-",
                "-C",
                "/tmp/archive",
                ".",
            ],
            stdout=wal,
            check=True,
            timeout=60,
        )
        wal.seek(0)
        subprocess.run(
            [
                "kubectl",
                "exec",
                "-i",
                "restore",
                "--",
                "tar",
                "xzf",
                "-",
                "-C",
                "/tmp/archive",
            ],
            stdin=wal,
            check=True,
            timeout=60,
        )
    k(
        "exec",
        "restore",
        "--",
        "sh",
        "-ec",
        """
cat >> "$PGDATA/postgresql.conf" <<'CONF'
restore_command = 'cp /tmp/archive/%f %p'
recovery_target_name = 'agentgate_checkpoint'
recovery_target_action = 'promote'
listen_addresses = ''
CONF
gosu postgres touch "$PGDATA/recovery.signal"
gosu postgres pg_ctl start -l /tmp/restore.log -w -t 45 || { tail -20 /tmp/restore.log; exit 1; }
""",
    )
    until(
        lambda: sql("SELECT pg_is_in_recovery()", "restore") == "f",
        "PITR did not promote",
    )
    assert sql("SELECT id FROM ag_events ORDER BY id", "restore") == events
    print(
        "Verified base backup and WAL replay through the named restore point, excluding later events"
    )


def failover():
    password = secrets.token_urlsafe()
    secret("replica-auth", {"PGPASSWORD": password})
    sql(f"CREATE ROLE standby LOGIN REPLICATION PASSWORD '{password}'")
    k(
        "exec",
        "primary",
        "--",
        "sh",
        "-ec",
        '''echo 'hostssl replication standby all scram-sha-256' >> "$PGDATA/pg_hba.conf"''',
    )
    sql("SELECT pg_reload_conf()")
    point_in_time_restore()
    pod(
        "replica",
        PG,
        mounts={"/tls": "db-tls"},
        envFrom=[{"secretRef": {"name": "replica-auth"}}],
        command=[
            "sh",
            "-ec",
            """cp /tls/server.key /tmp/db.key
chown postgres /tmp/db.key "$PGDATA"
chmod 600 /tmp/db.key
chmod 700 "$PGDATA"
gosu postgres pg_basebackup -d "host=db.default.svc user=standby sslmode=verify-full sslrootcert=/tls/server.crt" -R -D "$PGDATA" -X stream -c fast
exec gosu postgres postgres -c ssl=on -c ssl_cert_file=/tls/server.crt -c ssl_key_file=/tmp/db.key""",
        ],
        readinessProbe={
            "exec": {"command": ["pg_isready", "-U", "postgres", "-h", "127.0.0.1"]},
            "periodSeconds": 2,
        },
    )
    wait("replica")
    until(
        lambda: sql("SELECT state FROM pg_stat_replication") == "streaming",
        "replica offline",
    )
    sql("ALTER SYSTEM SET synchronous_standby_names='*'")
    sql("SELECT pg_reload_conf()")
    until(
        lambda: sql("SELECT sync_state FROM pg_stat_replication") == "sync",
        "synchronization failed",
    )
    # Acknowledged audit records must survive loss of the primary.
    client_run("check")
    count = sql("SELECT count(*) FROM ag_events")
    until(
        lambda: sql("SELECT count(*) FROM ag_events", "replica") == count, "audit lag"
    )
    started = time.monotonic()
    k("delete", "pod/primary", "--grace-period=5")
    k(
        "exec",
        "replica",
        "--",
        "gosu",
        "postgres",
        "pg_ctl",
        "promote",
        "-w",
        "-t",
        "20",
    )
    k("patch", "service", "db", "-p", '{"spec":{"selector":{"app":"replica"}}}')
    assert sql("SELECT count(*) FROM ag_events", "replica") == count
    until(
        lambda: (
            k("get", "deployment", "gate", "-o", "jsonpath={.status.readyReplicas}")
            == "2"
        ),
        "gateways not ready",
    )
    for _ in range(10):
        try:
            client_run("check")
            break
        except subprocess.CalledProcessError:
            time.sleep(1)
    else:
        raise RuntimeError("service did not recover")
    elapsed = time.monotonic() - started
    assert elapsed < 60 and int(sql("SELECT count(*) FROM ag_events", "replica")) > int(
        count
    )
    print(
        "Promoted replica and resumed audited requests in",
        round(elapsed, 1),
        "s with",
        count,
        "prior events preserved",
        flush=True,
    )


def main():
    if not __debug__:
        raise SystemExit("Acceptance tests require assertions enabled")
    context = k("config", "current-context")
    if (
        context != "kind-" + os.environ.get("AGENTGATE_KIND_NAME", "")
        or not context.startswith("kind-agcheck-")
        or not os.getenv("KUBECONFIG")
    ):
        raise SystemExit("Dedicated disposable kind required")
    with tempfile.TemporaryDirectory() as folder:
        directory = Path(folder)
        env = {**os.environ, "HOME": folder, "AGENTGATE_TEST_RUN": secrets.token_hex(8)}
        subprocess.run(
            ["./agentgate", "init"], env=env, check=True, stdout=subprocess.DEVNULL
        )
        home = next((directory / ".local/share").glob("agentgate-*"))
        if HA:
            k(
                "wait",
                "--for=condition=Ready",
                "cluster.postgresql.cnpg.io/gate-db",
                "--timeout=300s",
            )
            db_ca = base64.b64decode(
                k("get", "secret", "gate-db-ca", "-o", r"jsonpath={.data.ca\.crt}")
            ).decode()
        else:
            db_ca = tls(directory, "db.default.svc")
        bundle = db_ca + tls(directory, "login.default.svc")
        create("ConfigMap", "trust", data={"ca.crt": bundle})
        secret("trust-secret", {"ca.crt": bundle})
        identity(home)
        if not HA:
            database()
        access()
        if not HA:
            wait("primary")
        settings(home)
        wait("login")
        k("apply", "--dry-run=server", "-f", "ops/agentgate/archive.example.yaml")
        install()
        print("Self-hosted installation ready", flush=True)
        verify_database_grants()
        exercise(home)


if __name__ == "__main__":
    main()
