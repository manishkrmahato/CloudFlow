"""Measure encoding quality on three deterministic synthetic image classes."""
import argparse
import csv
import hashlib
import io
import random
import statistics
import time
from pathlib import Path

from PIL import Image, ImageDraw

from app.operations import InvalidImage
from app.product_processing import process_product


def fixtures():
    size = (640, 480)
    gradient = Image.linear_gradient("L").resize(size).convert("RGB")
    graphic = Image.new("RGB", size, "white")
    drawing = ImageDraw.Draw(graphic)
    for y in range(20, size[1], 26):
        drawing.rectangle((20, y, 620, y + 18), fill="#176347")
        drawing.text((29, y + 2), f"CloudFlow test row {y}", fill="white")
    noise = Image.frombytes("RGB", size, random.Random(4627).randbytes(640 * 480 * 3))
    return {"gradient": gradient, "graphic": graphic, "noise": noise}


def ssim(reference, result):
    a, b = reference.convert("L"), result.convert("L")
    scores = []
    for y in range(0, a.height, 8):
        for x in range(0, a.width, 8):
            region = (x, y, x + 8, y + 8)
            left = a.crop(region).get_flattened_data()
            right = b.crop(region).get_flattened_data()
            m1, m2 = statistics.mean(left), statistics.mean(right)
            v1, v2 = statistics.pvariance(left), statistics.pvariance(right)
            covariance = sum((p-m1)*(q-m2) for p, q in zip(left, right)) / len(left)
            scores.append(((2*m1*m2+6.5025)*(2*covariance+58.5225)) /
                          ((m1*m1+m2*m2+6.5025)*(v1+v2+58.5225)))
    return statistics.mean(scores)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--photo", type=Path, help="Pinned scikit-image astronaut.png fixture")
    args = parser.parse_args()
    records = []
    images = fixtures()
    if args.photo:
        source = args.photo.read_bytes()
        if hashlib.sha256(source).hexdigest() != "88431cd9653ccd539741b555fb0a46b61558b301d4110412b5bc28b5e3ea6cb5":
            parser.error("Photo does not match the benchmark fixture checksum")
        with Image.open(io.BytesIO(source)) as photo:
            images["astronaut"] = photo.convert("RGB")
    for name, image in images.items():
        original = io.BytesIO()
        image.save(original, "PNG")
        source = original.getvalue()
        for fmt in ("jpeg", "webp"):
            for quality in (55, 85, 95):
                spec = dict(name="smart_compress", format=fmt, quality=quality, min_quality=50)
                tick = time.perf_counter()
                output, *_ = process_product(source, spec)
                elapsed = time.perf_counter() - tick
                score = ssim(image, Image.open(io.BytesIO(output)))
                records.append(dict(image=name, operation="smart_compress", format=fmt, quality=quality,
                                    target_bytes="", input_bytes=len(source), output_bytes=len(output),
                                    ratio=len(source)/len(output), ssim=score, seconds=elapsed, success=True))
            for target in (1024, 8192, 32768):
                spec = dict(name="smart_fit", width=320, height=240, format=fmt, quality=90,
                            min_quality=50, target_bytes=target)
                tick = time.perf_counter()
                try:
                    output, *_ = process_product(source, spec)
                except InvalidImage:
                    output = None
                records.append(dict(image=name, operation="smart_fit", format=fmt, quality="",
                                    target_bytes=target, input_bytes=len(source),
                                    output_bytes=len(output) if output else "", ratio="", ssim="",
                                    seconds=time.perf_counter()-tick, success=bool(output)))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("w", newline="") as handle:
        writer = csv.DictWriter(handle, records[0])
        writer.writeheader()
        writer.writerows(records)


if __name__ == "__main__":
    main()
