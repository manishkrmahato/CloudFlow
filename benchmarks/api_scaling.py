"""Measure authenticated reads against the dedicated local Compose project."""

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import http.client
import json
from pathlib import Path
import re
import statistics
import subprocess
from threading import Event, Thread
from time import perf_counter, sleep


COMPOSE = ["docker", "compose", "--env-file", ".env.example", "-f", "compose.dev.yml",
           "-f", "compose.api-scale.yml", "-p", "cloudflow-api-scale"]


def compose(*args):
    return subprocess.check_output([*COMPOSE, *args], text=True)


def request(connection, method, path, token=None, payload=None):
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    if payload is not None:
        headers["Content-Type"] = "application/json"
    connection.request(method, path, json.dumps(payload) if payload is not None else None, headers)
    response = connection.getresponse()
    return response.status, response.read()


def recent_routes(marker):
    distribution = Counter()
    for line in compose("logs", "--no-log-prefix", "frontend").splitlines():
        if line.startswith("{"):
            entry = json.loads(line)
            if entry.get("sample") == marker:
                distribution[entry["upstream"]] += 1
    return dict(sorted(distribution.items()))


def memory_mib(value):
    size, unit = re.fullmatch(r"([\d.]+)([A-Za-z]+)", value).groups()
    return float(size) * {"B": 1 / 1048576, "KiB": 1 / 1024, "MiB": 1, "GiB": 1024}[unit]


def stats(ids, stop, samples):
    while not stop.is_set():
        output = subprocess.check_output(
            ["docker", "stats", "--no-stream", "--format", "{{json .}}", *ids], text=True
        )
        rows = [json.loads(line) for line in output.splitlines()]
        samples.append({
            "cpu_percent": sum(float(row["CPUPerc"].rstrip("%")) for row in rows),
            "memory_mib": sum(memory_mib(row["MemUsage"].split()[0]) for row in rows),
        })


def load(port, token, path, count, concurrency):
    def client(index):
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        try:
            samples = []
            for _ in range(index, count, concurrency):
                start = perf_counter()
                try:
                    code, _ = request(connection, "GET", path, token)
                except (OSError, http.client.HTTPException):
                    code = 0
                    connection.close()
                samples.append((code, (perf_counter() - start) * 1000))
            return samples
        finally:
            connection.close()

    start = perf_counter()
    with ThreadPoolExecutor(max_workers=concurrency) as pool:
        samples = [sample for batch in pool.map(client, range(concurrency)) for sample in batch]
    return samples, perf_counter() - start


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--requests", type=int, default=1500)
    parser.add_argument("--concurrency", type=int, default=16)
    parser.add_argument("--runs", type=int, default=5)
    args = parser.parse_args()
    if min(args.requests, args.concurrency, args.runs) < 1 or args.output.exists():
        parser.error("Specify positive counts and a new output file")
    credentials = {"email": "scaling-bench@example.com", "password": "LocalBenchmarkPassword123"}
    connection = http.client.HTTPConnection("127.0.0.1", args.port, timeout=10)
    status, body = request(connection, "POST", "/api/v1/auth/register", payload=credentials)
    if status == 409:
        status, body = request(connection, "POST", "/api/v1/auth/login", payload=credentials)
    connection.close()
    if status not in (200, 201):
        raise RuntimeError(f"Benchmark login failed with HTTP {status}")
    token = json.loads(body)["access_token"]
    endpoint = "/api/v1/jobs/summary"

    # Rotate the order to spread host warm-up and background activity across sizes.
    order = (1, 2, 4)
    with args.output.open("x", encoding="utf-8") as handle:
        for run in range(args.runs):
            for replicas in order[run % 3:] + order[:run % 3]:
                compose("up", "-d", "--no-deps", "--wait", "--scale", f"api={replicas}", "api")
                ids = compose("ps", "-q", "api").split()
                assert len(ids) == replicas
                sleep(6)
                load(args.port, token, endpoint, 100, args.concurrency)
                marker = f"bench-{int(perf_counter() * 1000000)}"
                resources = []
                stop = Event()
                sampler = Thread(target=stats, args=(ids, stop, resources))
                sampler.start()
                try:
                    samples, elapsed = load(args.port, token, endpoint + "?bench=" + marker,
                                            args.requests, args.concurrency)
                finally:
                    stop.set()
                    sampler.join()
                successes = sorted(ms for code, ms in samples if code == 200)
                codes = dict(Counter(code for code, _ in samples))
                row = {
                    "run": run + 1, "replicas": replicas, "requests": len(samples),
                    "concurrency": args.concurrency, "elapsed_s": elapsed,
                    "success_per_s": len(successes) / elapsed, "statuses": codes,
                    "latency_ms": {f"p{p}": successes[(p * len(successes) + 99) // 100 - 1]
                                   if successes else None for p in (50, 95, 99)},
                    "requests_by_upstream": recent_routes(marker), "resource_samples": resources,
                    "mean_sampled_api_cpu_percent": statistics.mean(r["cpu_percent"] for r in resources)
                    if resources else None,
                    "peak_sampled_api_memory_mib": max((r["memory_mib"] for r in resources), default=None),
                }
                print(json.dumps(row), file=handle, flush=True)
                print(f"{replicas} replicas, run {run + 1}: {row['success_per_s']:.1f}/s, {codes}", flush=True)


if __name__ == "__main__":
    main()
