"""Check whether earlier Smart Fit misses were caused by quality sampling."""
import argparse
import csv
import hashlib
import io
from pathlib import Path

from PIL import Image

from quality import fixtures


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("photo", type=Path)
    parser.add_argument("phase6", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if hashlib.sha256(args.photo.read_bytes()).hexdigest() != "88431cd9653ccd539741b555fb0a46b61558b301d4110412b5bc28b5e3ea6cb5":
        parser.error("Use the pinned benchmark photograph")
    images = fixtures()
    with Image.open(args.photo) as photo:
        images["astronaut"] = photo.convert("RGB")
    with args.phase6.open() as stream:
        misses = [row for row in csv.DictReader(stream)
                  if row["operation"] == "smart_fit" and row["success"] == "False"]
    results = {}
    for image, fmt in {(row["image"], row["format"]) for row in misses}:
        pixels = images[image].copy()
        pixels.thumbnail((320, 240), Image.Resampling.LANCZOS)
        pixels.info.clear()
        sizes = []
        for quality in range(50, 91):
            output = io.BytesIO()
            pixels.save(output, fmt.upper(), quality=quality)
            sizes.append((output.tell(), quality))
        results[image, fmt] = min(sizes)
    with args.output.open("w", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["image", "format", "target_bytes", "smallest_bytes", "quality_at_minimum", "quality_sweep_met_target"])
        for row in misses:
            target = int(row["target_bytes"])
            size, quality = results[row["image"], row["format"]]
            writer.writerow([row["image"], row["format"], target, size, quality, size <= target])


if __name__ == "__main__":
    main()
