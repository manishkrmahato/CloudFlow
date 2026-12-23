"""Measure a preloaded worker backlog with PostgreSQL and loopback Moto."""
import argparse
import csv
import io
import json
import os
import random
import socket
import statistics
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

import boto3
import httpx
import psutil
from PIL import Image, ImageDraw
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url


def fixture():
    rng = random.Random(4627)
    image = Image.frombytes("RGB", (640, 480), rng.randbytes(640 * 480 * 3))
    result = io.BytesIO()
    image.save(result, "JPEG", quality=82)
    return result.getvalue()


def wait_for(check, timeout=180):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        try:
            value = check()
            if value:
                return value
        except httpx.TransportError:
            pass
        time.sleep(0.05)
    raise TimeoutError("Local benchmark condition timed out")


def run(args, root, version, count, replicas, repeat, scenario="backlog"):
    schema = "bench_" + uuid4().hex
    url = make_url(args.database)
    engine = create_engine(url)
    database = url.update_query_dict({"options": f"-csearch_path={schema}"})
    with engine.begin() as conn:
        conn.execute(text(f"CREATE SCHEMA {schema}"))
    data = create_engine(database)
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = str(probe.getsockname()[1])
    endpoint = f"http://127.0.0.1:{port}"
    credentials = dict(aws_access_key_id="local", aws_secret_access_key="local", region_name="us-east-1",
                       endpoint_url=endpoint)
    queue_url = endpoint + "/123456789012/benchmark"
    children = []
    with tempfile.TemporaryDirectory() as temp:
        env = {k: v for k, v in os.environ.items() if not k.startswith("AWS_")}
        dependencies = args.release_pythonpath.split(os.pathsep) if version == "2.0" and args.release_pythonpath else []
        env.update(PYTHONPATH=os.pathsep.join([str(root / "backend"), str(root), *dependencies, *sys.path]),
                   DATABASE_URL=database.render_as_string(hide_password=False),
                   JWT_SECRET="benchmark-local-only-signing-key", ENVIRONMENT="local",
                   AWS_REGION="us-east-1", AWS_ACCESS_KEY_ID="local", AWS_SECRET_ACCESS_KEY="local",
                   AWS_EC2_METADATA_DISABLED="true", AWS_ENDPOINT_URL=endpoint,
                   AWS_CONFIG_FILE=os.devnull, AWS_SHARED_CREDENTIALS_FILE=os.devnull,
                   AWS_S3_BUCKET="benchmark", AWS_SQS_QUEUE_URL=queue_url,
                   AWS_SQS_VISIBILITY_TIMEOUT="30", WORKER_POLL_SECONDS="2", WORKER_RECOVERY_SECONDS="3")
        if scenario == "crash":
            env["AWS_SQS_VISIBILITY_TIMEOUT"] = "3"

        def start(code, *options):
            proc = subprocess.Popen([sys.executable, "-c", code, *options], cwd=temp, env=env,
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            children.append(proc)
            return psutil.Process(proc.pid)

        try:
            emulator = start("from moto.server import main; main()", "-H", "127.0.0.1", "-p", port)
            wait_for(lambda: httpx.get(endpoint, trust_env=False).is_success, 30)
            s3 = boto3.client("s3", **credentials)
            sqs = boto3.client("sqs", **credentials)
            s3.create_bucket(Bucket="benchmark")
            sqs.create_queue(QueueName="benchmark")
            migrate = ("from alembic import command; from alembic.config import Config; "
                       "import sys; c=Config(sys.argv[1]); c.set_main_option('script_location',sys.argv[2]); "
                       "command.upgrade(c,'head')")
            subprocess.run([sys.executable, "-c", migrate, str(root / "backend/alembic.ini"),
                            str(root / "backend/alembic")], cwd=temp, env=env, check=True,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            if scenario == "api":
                with socket.socket() as probe:
                    probe.bind(("127.0.0.1", 0))
                    api_port = probe.getsockname()[1]
                api_url = f"http://127.0.0.1:{api_port}"
                start(f"import uvicorn; uvicorn.run('app.main:app',host='127.0.0.1',port={api_port})")
                wait_for(lambda: httpx.get(api_url + "/health", trust_env=False).is_success, 30)
                with httpx.Client(base_url=api_url, trust_env=False, timeout=30) as client:
                    registered = client.post("/api/v1/auth/register", json={
                        "email": "benchmark@example.com", "password": "isolated-benchmark-password",
                    })
                    registered.raise_for_status()
                    authorization = {"Authorization": "Bearer " + registered.json()["access_token"]}
            user = uuid4()
            jobs = [{"id": uuid4(), "owner": user, "key": f"source/{i}.jpg",
                     "options": json.dumps({"name": "resize", "width": 320})} for i in range(count)]
            image = fixture()
            if scenario != "api":
                for job in jobs:
                    s3.put_object(Bucket="benchmark", Key=job["key"], Body=image)
                with data.begin() as conn:
                    conn.execute(text("INSERT INTO users VALUES (:id, 'bench@example.com', 'unused', now())"), {"id": user})
                    conn.execute(text("""
                        INSERT INTO jobs (id,user_id,filename,operation,options_json,status,input_s3_key,attempt_count,created_at)
                        VALUES (:id,:owner,'fixture.jpg','resize',:options,'QUEUED',:key,0,now())
                    """), jobs)
            messages = [] if scenario == "api" else jobs * (2 if scenario == "duplicates" else 1)
            if scenario == "queue_outage":
                with data.begin() as conn:
                    conn.execute(text("INSERT INTO job_dispatch (job_id) VALUES (:id)"), jobs)
                messages = []
            if scenario == "cache":
                digest = "a" * 64
                with data.begin() as conn:
                    conn.execute(text("UPDATE jobs SET cache_key = :key"), {"key": "6.1:" + digest})
            for start_at in range(0, len(messages), 10):
                entries = [{"Id": str(i), "MessageBody": str(job["id"])}
                           for i, job in enumerate(messages[start_at:start_at+10])]
                response = sqs.send_message_batch(QueueUrl=queue_url, Entries=entries)
                if response.get("Failed"):
                    raise RuntimeError("Failed to preload benchmark messages")
            released = datetime.now(timezone.utc)
            start_at = time.perf_counter()
            program = "from runpy import run_module; run_module('worker.main',run_name='__main__')"
            if scenario == "crash":
                start("import time; from worker import main as w; w.render_result=lambda _: time.sleep(60); w.main()")
                def claimed():
                    with data.connect() as conn:
                        return conn.scalar(text("SELECT count(*) FROM jobs WHERE status='PROCESSING'"))
                wait_for(claimed)
                children[-1].kill()
                children[-1].wait(timeout=10)
                start_at = time.perf_counter()
                released = datetime.now(timezone.utc)
            if scenario == "queue_outage":
                program = ("from worker import main as w\n"
                           "class Queue:\n"
                           "    def send_message(self, **kw): raise OSError('injected queue outage')\n"
                           "    def receive_message(self, **kw): raise OSError('injected queue outage')\n"
                           "w.sqs=Queue; w.main()")
            if scenario == "database_error":
                program = ("from sqlalchemy.exc import OperationalError\n"
                           "from worker import main as w\n"
                           "claim=w.claim\n"
                           "def fail_once(*args):\n"
                           "    w.claim=claim\n"
                           "    raise OperationalError('claim',{},OSError('injected database error'))\n"
                           "w.claim=fail_once; w.main()")
            workers = [start(program) for _ in range(replicas)]
            if scenario == "api":
                with httpx.Client(base_url=api_url, trust_env=False, timeout=60) as client:
                    for batch in range(0, count, 5):
                        files = []
                        for index in range(batch, min(batch + 5, count)):
                            with Image.open(io.BytesIO(image)) as variant:
                                ImageDraw.Draw(variant).rectangle((0, 0, 32, 32), fill=(index * 20, 70, 110))
                                content = io.BytesIO()
                                variant.save(content, "JPEG", quality=82)
                            files.append(("files", (f"fixture-{index}.jpg", content.getvalue(), "image/jpeg")))
                        response = client.post("/api/v1/jobs", headers=authorization,
                                               files=files, data={"operation": jobs[0]["options"]})
                        response.raise_for_status()
            rss = peak_emulator = 0

            def sample():
                nonlocal rss, peak_emulator
                rss = max(rss, sum(proc.memory_info().rss for proc in workers))
                peak_emulator = max(peak_emulator, emulator.memory_info().rss)
                with data.connect() as conn:
                    return conn.scalar(text("SELECT count(*) FROM jobs WHERE status IN ('COMPLETED','FAILED')")) == count

            wait_for(sample, args.timeout)
            finished = time.perf_counter()
            attrs = ["ApproximateNumberOfMessages", "ApproximateNumberOfMessagesNotVisible"]
            def drained():
                values = sqs.get_queue_attributes(QueueUrl=queue_url, AttributeNames=attrs)["Attributes"]
                return all(int(values[key]) == 0 for key in attrs)
            wait_for(drained, 30)
            drain_seconds = time.perf_counter() - start_at
            cpu = [proc.cpu_times() for proc in workers]
            with data.connect() as conn:
                rows = conn.execute(text("""
                    SELECT status::text, attempt_count,
                           extract(epoch FROM completed_at-started_at)::float AS processing_seconds,
                           extract(epoch FROM completed_at-CAST(:released AS timestamptz))::float AS backlog_seconds
                    FROM jobs ORDER BY id
                """), {"released": released}).mappings().all()
            completed = [row["backlog_seconds"] for row in rows if row["status"] == "COMPLETED"]
            if not completed:
                raise RuntimeError("No successful results")
            samples = sorted(completed)
            def percentile(fraction):
                import math
                return samples[math.ceil(len(samples) * fraction) - 1]
            header = dict(version=version, jobs=count, workers=replicas, repeat=repeat)
            if scenario != "backlog":
                header["scenario"] = scenario
            result = dict(**header, completed=len(completed), elapsed_s=finished-start_at,
                          drain_s=drain_seconds, throughput=len(completed)/(finished-start_at),
                          p50_s=statistics.median(samples), p95_s=percentile(.95), p99_s=percentile(.99),
                          worker_cpu_s=sum(t.user+t.system for t in cpu),
                          worker_peak_mib=rss/2**20, moto_peak_mib=peak_emulator/2**20)
            if scenario != "backlog":
                result["result_objects"] = s3.list_objects_v2(Bucket="benchmark", Prefix="results/")["KeyCount"]
                if scenario == "cache":
                    with data.connect() as conn:
                        result["cache_hits"] = conn.scalar(text("SELECT count(*) FROM jobs WHERE cache_hit"))
                        result["cold_processing_s"] = conn.scalar(text(
                            "SELECT extract(epoch FROM completed_at-started_at)::float FROM jobs WHERE NOT cache_hit"
                        ))
                        result["cached_processing_p50_s"] = conn.scalar(text(
                            "SELECT percentile_cont(0.5) WITHIN GROUP (ORDER BY extract(epoch FROM completed_at-started_at)) "
                            "FROM jobs WHERE cache_hit"
                        ))
            return result, [dict(**header, **row) for row in rows]
        finally:
            for child in reversed(children):
                child.kill()
                child.wait(timeout=10)
            data.dispose()
            with engine.begin() as conn:
                conn.execute(text(f"DROP SCHEMA {schema} CASCADE"))
            engine.dispose()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--database", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--repeats", type=int, default=5)
    parser.add_argument("--start-repeat", type=int, default=1)
    parser.add_argument("--timeout", type=int, default=360)
    parser.add_argument("--large", action="store_true", help="also run one 1,000-job workload")
    parser.add_argument("--scenario", choices=["crash", "duplicates", "queue_outage", "database_error", "cache"])
    parser.add_argument("--jobs", type=int, help="run one CloudFlow 2.0 backlog of this size")
    parser.add_argument("--workers", type=int, default=4, help="replicas for a single backlog")
    parser.add_argument("--release-pythonpath", help="Use the 2.0 dependency environment for its subprocesses")
    parser.add_argument("--pair-only", action="store_true", help="Run one 100-job, one-worker comparison")
    parser.add_argument("--api-pair", action="store_true", help="Run one 10-job comparison through the native APIs")
    args = parser.parse_args()
    url = make_url(args.database)
    if url.host not in {"127.0.0.1", "::1"} or url.query:
        parser.error("Use an isolated loopback PostgreSQL URL without query options")
    roots = {"1.0": args.baseline.resolve(), "2.0": Path(__file__).resolve().parents[2]}
    if args.repeats < 0 or args.timeout < 1 or args.workers < 1 or args.start_repeat < 1:
        parser.error("Invalid iteration count, replica count or timeout")
    if args.jobs is not None and args.jobs < 1:
        parser.error("--jobs must be positive")
    plan = [(version, 100, 1, repeat) for repeat in range(args.start_repeat, args.start_repeat + args.repeats)
            for version in (("1.0", "2.0") if repeat % 2 else ("2.0", "1.0"))]
    plan.extend(("2.0", 100, workers, 1) for workers in (2, 4, 8))
    if args.large:
        plan.append(("2.0", 1000, 4, 1))
    if args.scenario:
        plan = [("2.0", 1 if args.scenario == "crash" else 5, 1, 1)]
    elif args.jobs:
        plan = [("2.0", args.jobs, args.workers, 1)]
    elif args.pair_only:
        plan = [("1.0", 100, 1, 1), ("2.0", 100, 1, 1)]
    elif args.api_pair:
        plan = [("1.0", 10, 1, 1), ("2.0", 10, 1, 1)]
    args.output.mkdir(parents=True, exist_ok=True)
    with (args.output / "runs.csv").open("w", newline="") as runs, (args.output / "jobs.csv").open("w", newline="") as jobs:
        writers = None
        for version, count, workers, repeat in plan:
            scenario = args.scenario or ("api" if args.api_pair else "backlog")
            result, samples = run(args, roots[version], version, count, workers, repeat, scenario)
            if writers is None:
                writers = [csv.DictWriter(runs, result), csv.DictWriter(jobs, samples[0])]
                for writer in writers:
                    writer.writeheader()
            writers[0].writerow(result)
            writers[1].writerows(samples)
            runs.flush()
            jobs.flush()
            print(json.dumps(result), flush=True)


if __name__ == "__main__":
    main()
