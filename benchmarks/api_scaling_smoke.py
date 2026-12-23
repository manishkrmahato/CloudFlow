"""Check API replica loss and shared state in the dedicated local Compose stack."""

from concurrent.futures import ThreadPoolExecutor
import http.client
import json
import struct
import subprocess
from collections import Counter
from time import monotonic, sleep
from urllib.request import urlopen
from uuid import uuid4
import zlib

from api_scaling import COMPOSE, compose, load, recent_routes, request


def png(number):
    def chunk(kind, data):
        return (struct.pack(">I", len(data)) + kind + data +
                struct.pack(">I", zlib.crc32(kind + data)))

    return (bytes.fromhex("89504e470d0a1a0a") +
            chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)) +
            chunk(b"IDAT", zlib.compress(bytes([0, number, 80, 160]))) +
            chunk(b"IEND", b""))


def call(method, path, token=None, payload=None):
    connection = http.client.HTTPConnection("127.0.0.1", 8080, timeout=10)
    try:
        status, body = request(connection, method, path, token, payload)
        return status, json.loads(body)
    finally:
        connection.close()


def upload(token, number, marker, prefix):
    boundary = "cloudflow-scaling-test"
    body = (
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"operation\"\r\n\r\n"
        f'{{"name":"grayscale"}}\r\n--{boundary}\r\n'
        f'Content-Disposition: form-data; name="files"; filename="{prefix}-{number}.png"\r\n'
        "Content-Type: image/png\r\n\r\n"
    ).encode() + png(number) + f"\r\n--{boundary}--\r\n".encode()
    connection = http.client.HTTPConnection("127.0.0.1", 8080, timeout=10)
    try:
        connection.request("POST", "/api/v1/jobs?bench=" + marker, body, {
            "Content-Type": "multipart/form-data; boundary=" + boundary,
            "Authorization": "Bearer " + token,
        })
        response = connection.getresponse()
        data = response.read()
        return response.status, json.loads(data)["jobs"][0]["id"] if response.status == 202 else None
    finally:
        connection.close()


def check_counts(token, expected):
    deadline = monotonic() + 30
    while monotonic() < deadline:
        status, jobs = call("GET", "/api/v1/jobs", token)
        if status == 200 and len(jobs) == expected and all(j["status"] == "COMPLETED" for j in jobs):
            break
        sleep(0.5)
    else:
        raise AssertionError("Jobs did not reach the expected count and completed state")
    assert len({job["id"] for job in jobs}) == expected
    for job in jobs:
        status, body = call("GET", f"/api/v1/jobs/{job['id']}/download", token)
        assert status == 200 and body["url"].startswith("http://127.0.0.1:4566/")
        with urlopen(body["url"], timeout=5) as result:
            assert result.read(8) == bytes.fromhex("89504e470d0a1a0a")
    return jobs


def stop_during_upload(token, owner, tag, force):
    mode, replicas, number = ("kill", 2, 8) if force else ("stop", 1, 9)
    compose("up", "-d", "--no-deps", "--wait", "--scale", f"api={replicas}", "api")
    replicas_by_ip = {
        subprocess.check_output(["docker", "inspect", "-f",
            "{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}", api], text=True).strip(): api
        for api in compose("ps", "-q", "api").split()
    }
    sleep(6)
    psql = [*COMPOSE, "exec", "-T", "db", "psql", "-XAt", "-U", "cloudflow", "-d", "cloudflow"]
    marker = f"bench-{number}{tag}"
    with subprocess.Popen(
        psql, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True
    ) as locker:
        locker.stdin.write(f"BEGIN;\nSELECT id FROM users WHERE id='{owner}' FOR UPDATE;\n")
        locker.stdin.flush()
        assert locker.stdout.readline().strip() == "BEGIN"
        assert locker.stdout.readline().strip() == owner
        try:
            with ThreadPoolExecutor(max_workers=1) as pool:
                pending = pool.submit(upload, token, number, marker, tag)
                deadline = monotonic() + 5
                try:
                    while monotonic() < deadline:
                        blocked = subprocess.check_output([*psql, "-c",
                            "SELECT host(client_addr) FROM pg_stat_activity WHERE wait_event_type='Lock' "
                            "AND query LIKE 'SELECT users.id%FOR UPDATE' LIMIT 1"], text=True).strip()
                        if blocked:
                            break
                        sleep(0.1)
                    else:
                        raise AssertionError("Upload did not reach its PostgreSQL row lock")
                    with subprocess.Popen(["docker", mode, replicas_by_ip[blocked]],
                                          stdout=subprocess.DEVNULL) as stop:
                        if force:
                            assert stop.wait(timeout=10) == 0
                            assert pending.result()[0] == 502
                        else:
                            sleep(1)
                        locker.stdin.write("COMMIT;\n\\q\n")
                        locker.stdin.flush()
                        if not force:
                            assert pending.result()[0] == 202
                        assert stop.wait(timeout=70) == 0
                finally:
                    if locker.poll() is None:
                        locker.stdin.close()
        finally:
            locker.wait(timeout=5)
            compose("up", "-d", "--no-deps", "--wait", "--scale", "api=2", "api")
    sleep(6)
    deliveries = recent_routes(marker)
    assert sum(deliveries.values()) == 1 and all("," not in route for route in deliveries)


def refused_connection(token, tag):
    marker = "bench-7" + tag
    spare = subprocess.check_output([
        "docker", "run", "-d", "--rm", "--network", "cloudflow-api-scale_default",
        "--network-alias", "api", "--entrypoint", "sleep", "nginx:1.28-alpine", "60",
    ], text=True).strip()
    try:
        sleep(6)
        samples, _ = load(8080, token, "/api/v1/auth/me?bench=" + marker, 120, 8)
        routes = recent_routes(marker)
        assert all(code == 200 for code, _ in samples)
        retries = sum(n for route, n in routes.items() if "," in route)
        assert retries > 0, routes
        return retries
    finally:
        subprocess.run(["docker", "stop", spare], check=True, stdout=subprocess.DEVNULL)
        sleep(6)


def main():
    compose("up", "-d", "--no-deps", "--wait", "--scale", "api=2", "api")
    ids = compose("ps", "-q", "api").split()
    assert len(ids) == 2
    sleep(6)
    tag = str(uuid4().int)
    credentials = {"email": f"smoke-{tag}@example.com", "password": "LocalTestPassword123"}
    code, auth = call("POST", "/api/v1/auth/register", payload=credentials)
    assert code == 201
    token = auth["access_token"]
    assert call("POST", "/api/v1/auth/login", payload=credentials)[0] == 200
    assert call("GET", "/api/v1/auth/me")[0] == 401
    warm, _ = load(8080, token, "/api/v1/auth/me?bench=bench-1" + tag, 30, 6)
    assert all(code == 200 for code, _ in warm)
    assert len(recent_routes("bench-1" + tag)) == 2
    read_retries = refused_connection(token, tag)

    marker = "bench-2" + tag
    with ThreadPoolExecutor(max_workers=6) as pool:
        acknowledged = list(pool.map(lambda n: upload(token, n, marker, tag), range(6)))
    assert all(code == 202 for code, _ in acknowledged), acknowledged
    first = check_counts(token, 6)
    assert {job["id"] for job in first} == {job_id for _, job_id in acknowledged}
    code, other = call("POST", "/api/v1/auth/register", payload={
        **credentials, "email": f"other-{tag}@example.com",
    })
    assert code == 201
    assert call("GET", f"/api/v1/jobs/{first[0]['id']}", other["access_token"])[0] == 404

    started = monotonic()
    subprocess.run(["docker", "kill", ids[0]], check=True, stdout=subprocess.DEVNULL)
    read_marker = "bench-3" + tag
    failed_peer, _ = load(8080, token, "/api/v1/auth/me?bench=" + read_marker, 120, 8)
    fault_statuses = Counter(code for code, _ in failed_peer)
    assert fault_statuses[200] > 0 and set(fault_statuses) <= {200, 502, 503, 504}, fault_statuses
    read_routes = recent_routes(read_marker)
    assert sum(read_routes.values()) == 120
    sleep(6)
    settled, _ = load(8080, token, "/api/v1/auth/me", 30, 6)
    assert all(code == 200 for code, _ in settled)
    fault_marker = "bench-4" + tag
    code, _ = upload(token, 7, fault_marker, tag)
    assert code in (202, 502, 503, 504), code
    deliveries = recent_routes(fault_marker)
    assert sum(deliveries.values()) == 1 and all("," not in route for route in deliveries)
    check_counts(token, 6 + (code == 202))
    recovery = monotonic()
    compose("up", "-d", "--no-deps", "--wait", "--scale", "api=2", "api")
    sleep(6)
    after, _ = load(8080, token, "/api/v1/auth/me?bench=bench-5" + tag, 30, 6)
    assert all(code == 200 for code, _ in after)
    assert len(recent_routes("bench-5" + tag)) == 2
    recovered = monotonic()
    stop_during_upload(token, auth["user"]["id"], tag, force=True)
    check_counts(token, 6 + (code == 202))
    stop_during_upload(token, auth["user"]["id"], tag, force=False)
    check_counts(token, 7 + (code == 202))
    print(json.dumps({
        "first_uploads": 6, "read_requests_after_kill": len(failed_peer),
        "read_statuses_after_kill": dict(fault_statuses), "safe_connection_retries": read_retries,
        "read_upstream_routes": read_routes,
        "fault_probe_seconds": recovery - started, "upload_status_during_fault": code,
        "upload_upstream_hops": deliveries, "recovery_check_seconds": recovered - recovery,
        "received_replicas_after_restart": 2, "in_flight_upload_during_sigterm": 202,
        "in_flight_upload_during_sigkill": 502, "ambiguous_upload_replayed": False,
    }))


if __name__ == "__main__":
    main()
