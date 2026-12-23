"""Generate deterministic fixtures and measure image operations on Linux."""

import argparse
import io
import json
import resource
import subprocess
import sys
from pathlib import Path
from random import Random
from time import perf_counter

from PIL import Image, ImageDraw
from PIL.ImageChops import difference


SIZES = [(4000, 2000), (4000, 3000), (6000, 4000), (8000, 6000)]
FORMATS = ("JPEG", "PNG", "WEBP")
OPERATIONS = {
    "contain": {"name": "smart_fit", "width": 1200, "height": 900, "format": "png", "quality": 90, "min_quality": 50},
    "crop": {"name": "smart_fit", "width": 800, "height": 800, "fit": "crop", "format": "png", "quality": 90, "min_quality": 50},
    "pad": {"name": "smart_fit", "width": 800, "height": 800, "fit": "pad", "format": "png", "quality": 90, "min_quality": 50},
    "smart_compress": {"name": "smart_compress", "format": "webp", "quality": 80, "min_quality": 50},
    "workflow": {"name": "workflow", "steps": [{"name": "resize", "width": 1200}, {"name": "grayscale"}]},
    "resize": {"name": "resize", "width": 1200},
    "compress": {"name": "compress", "quality": 80},
    "grayscale": {"name": "grayscale"},
    "jpeg_to_png": {"name": "jpeg_to_png"},
    "png_to_jpeg": {"name": "png_to_jpeg"},
}


def generate(directory):
    directory.mkdir(parents=True, exist_ok=True)
    for width, height in SIZES:
        mp = width * height // 1_000_000
        image = Image.new("RGB", (width, height))
        draw = ImageDraw.Draw(image)
        for top in range(0, height, 32):
            for left in range(0, width, 32):
                draw.rectangle((left, top, left + 31, top + 31),
                               fill=((left // 3 + top) % 256, (left + top // 4) % 256, (left // 5 + top // 7) % 256))
        for fmt in FORMATS:
            path = directory / f"{mp}.{fmt.lower()}"
            image.save(path, fmt, quality=90)
            if fmt == "JPEG":
                with Image.open(path) as reference:
                    reference.thumbnail((1200, 900), Image.Resampling.LANCZOS)
                    reference.save(directory / f"{mp}.reference.png")


def generate_stress(directory):
    directory.mkdir(parents=True, exist_ok=True)
    tile = Image.frombytes("RGB", (512, 512), Random(2607).randbytes(512 * 512 * 3))
    image = Image.new("RGB", (6000, 4000))
    for y in range(0, 4000, tile.height):
        for x in range(0, 6000, tile.width):
            image.paste(tile, (x, y))
    path = directory / "24.jpeg"
    image.save(path, "JPEG", quality=22, subsampling=0)
    assert path.stat().st_size < 10 * 1024 * 1024
    with Image.open(path) as reference:
        reference.thumbnail((1200, 900), Image.Resampling.LANCZOS)
        reference.save(directory / "24.reference.png")


def luma_ssim(image, reference):
    """Mean SSIM over non-overlapping 8 by 8 luma blocks."""
    image, reference = image.convert("L"), reference.convert("L")
    c1, c2 = (0.01 * 255) ** 2, (0.03 * 255) ** 2
    scores = []
    for y in range(0, image.height - 7, 8):
        for x in range(0, image.width - 7, 8):
            box = (x, y, x + 8, y + 8)
            a, b = image.crop(box).tobytes(), reference.crop(box).tobytes()
            mean_a, mean_b = sum(a) / 64, sum(b) / 64
            var_a = sum(v * v for v in a) / 64 - mean_a ** 2
            var_b = sum(v * v for v in b) / 64 - mean_b ** 2
            cov = sum(v * w for v, w in zip(a, b)) / 64 - mean_a * mean_b
            scores.append((2 * mean_a * mean_b + c1) * (2 * cov + c2) /
                          ((mean_a ** 2 + mean_b ** 2 + c1) * (var_a + var_b + c2)))
    return round(sum(scores) / len(scores), 6)


def measure(directory, mp, fmt, operation):
    from app.operations import InvalidImage, process_image
    from app.product_processing import verified_product_format
    from worker.main import render_product

    options = OPERATIONS["contain" if operation == "creator" else operation]
    path = directory / f"{mp}.{fmt.lower()}"
    baseline = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    start = perf_counter()
    result = {}
    try:
        if operation == "creator":
            with path.open("rb") as source:
                verified_product_format(source, {"name": "creator_studio"})
        if operation in {"contain", "crop", "pad", "smart_compress", "workflow", "creator"}:
            output, _, _, _ = render_product(path.read_bytes(), options)
        else:
            output, _, _ = process_image(path.read_bytes(), options)
    except (InvalidImage, OSError) as exc:
        output = b""
        result = {"error": str(exc)}
    result.update(mp=mp, source_format=fmt, operation=operation, input_bytes=path.stat().st_size,
                  seconds=round(perf_counter() - start, 4), child_peak_kib=resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss,
                  parent_baseline_kib=baseline, parent_peak_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
    if output:
        with Image.open(io.BytesIO(output)) as image:
            result.update(bytes=len(output), size=image.size, format=image.format, mode=image.mode)
            if fmt == "JPEG" and operation == "contain":
                with Image.open(directory / f"{mp}.reference.png") as reference:
                    histogram = difference(image.convert("RGB"), reference.convert("RGB")).histogram()
                    result["mean_absolute_channel_error"] = round(sum((index % 256) * count for index, count in enumerate(histogram)) /
                                                                  (3 * image.width * image.height), 3)
                    result["block_luma_ssim"] = luma_ssim(image, reference)
    cgroup = Path("/sys/fs/cgroup/memory.peak")
    if cgroup.exists():
        result["cgroup_peak_bytes"] = int(cgroup.read_text())
    print(json.dumps(result), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("directory", type=Path)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--case", nargs=3, metavar=("MP", "FORMAT", "OPERATION"))
    group.add_argument("--suite", choices=FORMATS)
    group.add_argument("--stress-fixture", action="store_true")
    arguments = parser.parse_args()
    if arguments.case:
        measure(arguments.directory, int(arguments.case[0]), *arguments.case[1:])
    elif arguments.suite:
        for width, height in SIZES:
            mp = width * height // 1_000_000
            for operation in [*OPERATIONS, "creator"]:
                if (operation == "jpeg_to_png" and arguments.suite != "JPEG" or
                        operation == "png_to_jpeg" and arguments.suite != "PNG"):
                    continue
                command = [sys.executable, __file__, str(arguments.directory), "--case",
                           str(mp), arguments.suite, operation]
                try:
                    process = subprocess.run(command, capture_output=True, timeout=40, check=True, text=True)
                    print(process.stdout.strip(), flush=True)
                except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
                    print(json.dumps({"mp": mp, "source_format": arguments.suite, "operation": operation,
                                      "harness_error": str(exc), "stderr": str(exc.stderr)}), flush=True)
    elif arguments.stress_fixture:
        generate_stress(arguments.directory)
    else:
        generate(arguments.directory)
