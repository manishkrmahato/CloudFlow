"""Render a throughput chart from measured runs."""
import argparse
import csv
import statistics
from collections import defaultdict
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("runs", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    groups = defaultdict(list)
    with args.runs.open() as handle:
        for row in csv.DictReader(handle):
            if row["jobs"] == "100":
                groups[(row["version"], int(row["workers"]))].append(float(row["throughput"]))
    if not groups:
        raise SystemExit("No 100-job data")
    maximum = max(value for values in groups.values() for value in values)
    height = 130 + 54 * len(groups)
    lines = [f'<svg xmlns="http://www.w3.org/2000/svg" width="810" height="{height}" viewBox="0 0 810 {height}" role="img" aria-label="Measured throughput for 100-job backlogs">',
             '<rect width="100%" height="100%" fill="#f5f8f6"/>',
             '<g font-family="Arial,sans-serif" fill="#162b23">',
             '<text x="25" y="36" font-size="22" font-weight="bold">CloudFlow worker throughput</text>',
             '<text x="25" y="63" font-size="14">100 queued jobs · native Windows processes with loopback PostgreSQL and Moto</text>']
    for index, ((version, workers), values) in enumerate(sorted(groups.items())):
        y = 105 + index * 54
        width = 365 * statistics.median(values) / maximum
        lines.extend([
            f'<text x="25" y="{y+5}" font-size="15">{version}, {workers} worker{"s" if workers != 1 else ""}</text>',
            f'<rect x="175" y="{y-13}" width="{width:.2f}" height="24" rx="4" fill="#176347"/>',
            f'<text x="{185+width:.2f}" y="{y+5}" font-size="14">{statistics.median(values):.2f} jobs/s · n={len(values)}</text>',
        ])
    lines.append('<text x="25" y="' + str(height-15) + '" font-size="13">Bars show median run throughput. Raw runs include latency, drain time, CPU and RSS.</text></g></svg>')
    args.output.write_text("\n".join(lines) + "\n", encoding="utf-8")
    quality = args.runs.with_name("quality.csv")
    if not quality.is_file():
        return
    with quality.open() as handle:
        cases = [row for row in csv.DictReader(handle) if row["operation"] == "smart_fit"]
    if not cases:
        return
    targets = sorted({int(row["target_bytes"]) for row in cases})
    groups = [(target, fmt, [row for row in cases if int(row["target_bytes"]) == target and row["format"] == fmt])
              for target in targets for fmt in ("jpeg", "webp")]
    height = 110 + 39 * len(groups)
    lines = [f'<svg xmlns="http://www.w3.org/2000/svg" width="720" height="{height}" viewBox="0 0 720 {height}" role="img" aria-label="Smart Fit target success by format and size">',
             '<rect width="100%" height="100%" fill="#f5f8f6"/>',
             '<g font-family="Arial,sans-serif" fill="#162b23">',
             '<text x="24" y="35" font-size="22" font-weight="bold">Smart Fit target-size success</text>',
             '<text x="24" y="59" font-size="14">Four fixed source images per format and target</text>']
    for idx, (target, fmt, samples) in enumerate(groups):
        passed = sum(row["success"] == "True" for row in samples)
        y = 89 + 39 * idx
        width = 330 * passed / len(samples)
        lines.extend([
            f'<text x="24" y="{y+4}" font-size="15">{target // 1024} KiB · {fmt.upper()}</text>',
            f'<rect x="180" y="{y-12}" width="330" height="22" rx="4" fill="#dce9e3"/>',
            f'<rect x="180" y="{y-12}" width="{width:.2f}" height="22" rx="4" fill="#176347"/>',
            f'<text x="526" y="{y+4}" font-size="14">{passed} / {len(samples)} targets met</text>',
        ])
    lines.append("</g></svg>")
    args.output.with_name("quality.svg").write_text("\n".join(lines) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
