# Source resolution and memory measurements

Smart Fit can decode supported JPEGs at a fraction of their stored size before applying EXIF orientation and resampling. This path is available for Contain with RGB or grayscale non-progressive JPEGs up to 24 MP and 12,000 pixels per side. The decoder must reduce the intermediate image to at most 4 MP. When it cannot, choose a smaller output box. The original orientation and aspect ratio determine the output dimensions.

| Tool | Source limit in the EC2 configuration |
| --- | --- |
| Smart Fit, Contain, eligible JPEG | 24 MP with decoder downsampling |
| Smart Fit, Contain, PNG or WebP | 8 MP |
| Smart Fit, Crop or Pad | 8 MP |
| Smart Compress, Creator Studio, Workflow Builder | 8 MP |
| Resize, Compress, Grayscale, JPEG to PNG, PNG to JPEG | 12 MP under the existing workspace setting |

The 10 MiB file, 12 MiB upload batch and 12 MiB encoded-output limits still apply. The worker allows 35 seconds for advanced subprocess execution and the optimizer has its existing 30-second budget. PNG and the current Pillow WebP decode path need a full-resolution pixel buffer. An early resize after decode cannot remove that allocation. Progressive JPEGs can need coefficient storage even when the eventual image is small. The browser displays stored dimensions from the image header and suppresses full-resolution previews above 8 MP.

## Acceptance results

One deterministic image per source size and format was tested on Docker Desktop Linux/amd64 with Pillow 13.0.0, a 384 MiB cgroup and 0.75 CPU. The operation matrix checked encoded dimensions, formats and output byte bounds against expected results. Of 116 cases, 42 produced the expected output and 74 reached the expected size rejection. Each conversion was run on its required input format. Creator Studio exercised its upload guard and one representative output; the browser suite exercised its preset controls.

| Source format | 8 MP accepted | 12 MP accepted | 24 MP accepted | 48 MP accepted | Highest worker RSS | Highest child RSS | Combined cgroup peak | Slowest successful case |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| JPEG | 10/10 | 5/10 | 1/10 | 0/10 | 166.7 MiB | 169.3 MiB | 221.2 MiB | 4.80 s |
| PNG | 10/10 | 4/10 | 0/10 | 0/10 | 165.5 MiB | 168.5 MiB | 220.6 MiB | 3.17 s |
| WebP | 9/9 | 3/9 | 0/9 | 0/9 | 259.5 MiB | 229.4 MiB | 282.0 MiB | 3.28 s |

The 24 MP JPEG generated a 1200 × 800 PNG in 2.45 to 3.58 seconds across three fresh cgroups, with 118.3 MiB maximum combined memory. The same input dimensions with a second, 8.58 MiB 4:4:4 noise fixture finished in 2.54 seconds and peaked at 134.6 MiB. Against full-decode Lanczos references, mean absolute channel error was 0.471/255 and 5.083/255, respectively. Mean SSIM over 8 × 8 luma blocks was 0.999 and 0.916. These measurements describe output differences on two fixtures. They cannot establish visual equivalence for photos or dense text.

An experimental 48 MP ceiling produced a 1200 × 900 PNG for one JPEG fixture on all three repeats, with 132.9 MiB maximum combined memory. That result does not cover different JPEG scan layouts, dense metadata or the wider range of output requests. The release retains 24 MP for the reduced path and the previous limits for full-resolution decode. The operation matrix measured rejections at unsupported sizes without forcing large full decodes. [Raw synthetic results](../benchmarks/source-resolution)

The final PostgreSQL-backed suite passed 94 tests. Chromium and WebKit passed the local feature journeys, administrator access checks, and layouts from 320 to 1440 pixels at 320, 360, 390, 430, 768, 1024 and 1440. Chromium exercised the real submission quota with the local pending-job cap set to 30 so it reached the minute limit first. The hardened release frontend was also exercised in both browsers for large-image metadata, mixed-batch rejection, oversized-output rejection, corrected submission and signed download. The Compose worker peaked at 154.5 MiB during local browser verification and recorded zero OOM events. These figures are from local acceptance testing.

## Reproducing the local measurements

Run from the repository root on Docker with Compose and Docker Linux containers. The fixture generator uses only synthetic data and must run separately from the measured cgroup. A suite gives each operation a fresh Python worker process but shares a cgroup across the format, so its cgroup peak is cumulative. Use `--case 24 JPEG contain` in a fresh container for a case-level combined peak. The benchmark records actual worker and advanced subprocess high-water RSS using Linux `getrusage`. Elapsed processing time includes subprocess startup and file reads but excludes S3, database, queue and network time.

```sh
docker compose -f compose.dev.yml build worker
mkdir -p /tmp/cloudflow-resolution
docker run --rm --network none -v "$PWD:/repo:ro" \
  -v /tmp/cloudflow-resolution:/fixtures --entrypoint python cloudflow-local-worker \
  /repo/benchmarks/source_resolution.py /fixtures
for format in JPEG PNG WEBP; do
  docker run --rm --network none --memory 384m --memory-swap 384m --cpus 0.75 \
    -w /repo -e PYTHONPATH=/repo/backend:/repo -e DATABASE_URL=sqlite:// \
    -e ENVIRONMENT=development -e JWT_SECRET=local-benchmark-only-not-a-real-secret \
    -e AWS_EC2_METADATA_DISABLED=true -e MAX_IMAGE_PIXELS=12000000 \
    -v "$PWD:/repo:ro" -v /tmp/cloudflow-resolution:/fixtures:ro \
    --entrypoint python cloudflow-local-worker \
    /repo/benchmarks/source_resolution.py /fixtures --suite "$format" \
    > "/tmp/cloudflow-resolution/$format.jsonl"
done
```

Generate the second JPEG with `--stress-fixture` in a separate fixture directory, then run `--case 24 JPEG contain` against that directory. The experimental runs changed `MAX_REDUCED_JPEG_PIXELS` to `48_000_000` in a disposable copy and used `--case 24 JPEG contain` and `--case 48 JPEG contain` in fresh cgroups.
