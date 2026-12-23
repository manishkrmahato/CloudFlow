"""Summarize the benchmark CSVs without inventing missing runs."""
import argparse
import csv
import statistics
from collections import defaultdict
from pathlib import Path


def rows(path):
    if path.is_file() and path.stat().st_size:
        with path.open(newline="", encoding="utf-8-sig") as handle:
            return list(csv.DictReader(handle))
    return []


def median(group, key):
    return statistics.median(float(row[key]) for row in group)


def write(directory):
    runs = rows(directory / "runs.csv")
    groups = defaultdict(list)
    for row in runs:
        groups[(row["version"], int(row["jobs"]), int(row["workers"]))].append(row)
    lines = ["# Measured results", "", "## Worker backlog", "",
             "| Version | Jobs/run | Workers | Runs | Completed | Median jobs/s (range) | Median p50 / p95 / p99 (s) | Median drain (s) | CPU seconds | Peak worker RSS (MiB) |",
             "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"]
    for (version, count, workers), group in sorted(groups.items()):
        rate = [float(row["throughput"]) for row in group]
        finished = sum(int(row["completed"]) for row in group)
        latency = " / ".join(f"{median(group, key):.2f}" for key in ("p50_s", "p95_s", "p99_s"))
        lines.append(f"| {version} | {count} | {workers} | {len(group)} | {finished}/{count * len(group)} | "
                     f"{statistics.median(rate):.2f} ({min(rate):.2f} to {max(rate):.2f}) | {latency} | "
                     f"{median(group, 'drain_s'):.2f} | {median(group, 'worker_cpu_s'):.2f} | "
                     f"{max(float(row['worker_peak_mib']) for row in group):.1f} |")
    a = groups.get(("1.0", 100, 1))
    b = groups.get(("2.0", 100, 1))
    if a and b:
        factor = median(b, "throughput") / median(a, "throughput")
        decrease = (1 - median(b, "p95_s") / median(a, "p95_s")) * 100
        lines += ["", f"In this local backlog, the one-worker median was **{factor:.2f}×** the baseline throughput. "
                  f"Median run p95 was **{decrease:.1f}% lower**. Baseline n={len(a)} and 2.0 n={len(b)}."]
    lines += ["", "The host ran native Windows workers and loopback PostgreSQL 16 and Moto 5.1.22. "
              "The Windows 11 host had 16 logical processors and 15.72 GiB RAM. The measurements include startup "
              "and share a workstation with normal background activity and some validation runs. "
              "Single runs do not estimate variability. The 10,000-job workload was excluded to limit emulator memory growth and runtime.",
              "", "## Release dependency comparison", ""]
    pair = rows(directory / "release-worker-pair" / "runs.csv")
    for row in pair:
        lines.append(f"- {row['version']} worker with its own pinned dependencies completed "
                     f"{row['completed']}/{row['jobs']} jobs at {float(row['throughput']):.2f} jobs/s. "
                     f"Backlog p95 was {float(row['p95_s']):.2f} seconds and peak worker RSS was "
                     f"{float(row['worker_peak_mib']):.1f} MiB.")
    lines += ["", "This is one preloaded worker run per version using each version's own dependencies. "
              "It excludes API submission, frontend delivery and AWS networking."]
    api_pair = rows(directory / "release-api-pair" / "runs.csv")
    if api_pair:
        lines += ["", "A separate native API pair used two multipart batches of five distinct resize inputs per version. "
                  "Timing includes worker startup, building the fixture batches and submitting them through HTTP. "
                  "Each version ran once."]
        for row in api_pair:
            lines.append(f"- {row['version']} completed {row['completed']}/{row['jobs']} API jobs in "
                         f"{float(row['elapsed_s']):.2f} seconds. Backlog p95 was {float(row['p95_s']):.2f} seconds.")
    lines += ["", "## Recovery and cache", ""]
    for name in ("crash", "duplicates", "queue_outage", "database_error", "cache"):
        sample = rows(directory / name / "runs.csv")
        if not sample:
            lines.append(f"- {name.replace('_', ' ').capitalize()} had no recorded run.")
            continue
        row = sample[0]
        objects = int(row["result_objects"])
        sentence = (f"- {name.replace('_', ' ').capitalize()} completed {row['completed']}/{row['jobs']} jobs "
                    f"in {float(row['elapsed_s']):.2f} seconds with {objects} visible result "
                    f"object{'s' if objects != 1 else ''}.")
        if name == "cache":
            sentence += (f" {row['cache_hits']} jobs reused the first result. Cold processing took "
                         f"{float(row['cold_processing_s']):.3f} seconds, and the cached median was "
                         f"{float(row['cached_processing_p50_s']):.3f} seconds.")
        lines.append(sentence)
    lines += ["", "The database scenario injects one claim error. Database heartbeat and commit failures were also tested against isolated PostgreSQL. "
              "A full database outage recovery time was not measured.", "", "## Image quality", ""]
    quality = rows(directory / "quality.csv")
    for fmt in ("jpeg", "webp"):
        compression = [row for row in quality if row["operation"] == "smart_compress" and row["format"] == fmt]
        targeted = [row for row in quality if row["operation"] == "smart_fit" and row["format"] == fmt]
        if compression:
            lines.append(f"- {fmt.upper()} compression covered {len(compression)} encodes. "
                         f"Median source-to-output ratio was {median(compression, 'ratio'):.2f}× and median luminance "
                         f"SSIM was {median(compression, 'ssim'):.4f}.")
        if targeted:
            successful = sum(row["success"] == "True" for row in targeted)
            lines.append(f"- {fmt.upper()} met {successful}/{len(targeted)} Smart Fit size targets.")
    lines += ["", "## Frontend", ""]
    frontend = rows(directory / "frontend.csv")
    for profile in ("desktop", "simulated_mobile"):
        sample = [row for row in frontend if row["profile"] == profile]
        if sample:
            paint = [float(row["fcp_ms"]) for row in sample]
            lines.append(f"- {profile.replace('_', ' ').capitalize()} sign-in median FCP was "
                         f"{statistics.median(paint):.0f} ms ({min(paint):.0f} to {max(paint):.0f} ms) "
                         f"and median load was {median(sample, 'load_ms'):.0f} ms across {len(sample)} fresh contexts.")
    if not frontend:
        lines.append("No browser timing run was recorded.")
    (directory / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("results", type=Path)
    write(parser.parse_args().results)
