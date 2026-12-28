"""Disposable kind acceptance test. Never use a user's current cluster or credentials."""

import json
import os
import secrets
import subprocess
import tempfile
import time
from pathlib import Path

IMAGE = "agentgate-local:2"
PG = "postgres:17-alpine"
KC = "quay.io/keycloak/keycloak:26.4.7"
HOST = "gateway.example.test"
ISSUER = "https://login.default.svc:8443/realms/agentgate"


def run(*args, data=None):
    return subprocess.run(
        args, input=data, text=True, stdout=subprocess.PIPE, check=True, timeout=180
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


def sql(query, server="primary"):
    return k(
        "exec",
        "-i",
        server,
        "--",
        "psql",
        "-v",
        "ON_ERROR_STOP=1",
        "-Atq",
        "-U",
        "postgres",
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
exec docker-entrypoint.sh postgres -c ssl=on -c ssl_cert_file=/tls/server.crt -c ssl_key_file=/tmp/db.key""",
        ],
        readinessProbe={
            "exec": {"command": ["pg_isready", "-U", "postgres", "-h", "127.0.0.1"]},
            "periodSeconds": 2,
        },
    )


def identity(home):
    realm = json.loads((home / "realm.json").read_text())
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
    owner, app = secrets.token_urlsafe(), secrets.token_urlsafe()
    sql(f"""CREATE ROLE owner_ag LOGIN PASSWORD '{owner}';
    CREATE ROLE app_ag LOGIN PASSWORD '{app}';
    GRANT CREATE ON SCHEMA public TO owner_ag;""")
    for role, password in [("owner_ag", owner), ("app_ag", app)]:
        secret(
            role.replace("_", "-"),
            {
                "AGENTGATE_CONFIG_JSON": json.dumps(cfg),
                "AGENTGATE_DATABASE_URL": f"postgresql://{role}:{password}@db.default.svc/postgres?sslmode=verify-full&sslrootcert=/var/run/agentgate/trust/ca.crt",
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
    sql("""GRANT USAGE ON SCHEMA public TO app_ag;
        GRANT SELECT ON ag_schema,ag_events,ag_retries,ag_requests,ag_cursors,
            ag_budget,ag_reviews,ag_incidents TO app_ag;
        GRANT INSERT ON ag_events,ag_retries,ag_requests,ag_cursors,ag_budget TO app_ag;
        GRANT UPDATE ON ag_requests,ag_budget TO app_ag;
        GRANT DELETE ON ag_cursors,ag_budget TO app_ag;""")
    assert sql("SELECT has_table_privilege('app_ag','ag_events','delete')") == "f"


def install():
    run(
        "helm",
        "install",
        "gate",
        "infra/helm/agentgate",
        "--wait",
        "--timeout",
        "120s",
        "--set",
        "image="
        + IMAGE
        + ",existingSecret=app-ag,origin=https://"
        + HOST
        + ",workloadServiceAccount=reader,trustConfigMap=trust",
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


def exercise(home):
    from concurrent.futures import ThreadPoolExecutor

    secret("client", {"triage": (home / "triage").read_text()})
    pod(
        "probe",
        IMAGE,
        mounts={"/client": "client", "/trust": "trust-secret"},
        command=["python", "-c", "import time; time.sleep(600)"],
    )
    wait("probe")
    print(
        client_run("check", *os.getenv("AGENTGATE_PUBLIC_PR", "").split()), flush=True
    )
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
    assert zones == {"trial-a", "trial-b"}
    print("Verified ready replicas on two distinct workers and zone labels", flush=True)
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
        print(ongoing.result(), flush=True)
    k("uncordon", victim)
    k("rollout", "restart", "deployment/gate")
    k("rollout", "status", "deployment/gate", "--timeout=90s")
    assert gateway_workers() == original
    assert (
        int(
            sql(
                "SELECT count(*) FROM ag_events WHERE outcome='allowed' AND tool='k8s_workload_health'"
            )
        )
        >= 301
    )
    print("Worker drain, rescheduling and rolling restart passed", flush=True)
    failover()


def until(condition, description):
    deadline = time.monotonic() + 50
    while not condition():
        if time.monotonic() > deadline:
            raise RuntimeError(description)
        time.sleep(1)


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
    context = k("config", "current-context")
    if not context.startswith("kind-agcheck") or not os.getenv("KUBECONFIG"):
        raise SystemExit("Dedicated disposable kind required")
    with tempfile.TemporaryDirectory() as folder:
        directory = Path(folder)
        env = {**os.environ, "HOME": folder, "AGENTGATE_TEST_RUN": secrets.token_hex(8)}
        subprocess.run(
            ["./agentgate", "init"], env=env, check=True, stdout=subprocess.DEVNULL
        )
        home = next((directory / ".local/share").glob("agentgate-*"))
        bundle = tls(directory, "db.default.svc") + tls(directory, "login.default.svc")
        create("ConfigMap", "trust", data={"ca.crt": bundle})
        secret("trust-secret", {"ca.crt": bundle})
        identity(home)
        database()
        access()
        wait("primary")
        settings(home)
        wait("login")
        install()
        print("Self-hosted installation ready", flush=True)
        verify_database_grants()
        exercise(home)


if __name__ == "__main__":
    main()
