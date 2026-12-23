# Measured results

## Worker backlog

| Version | Jobs/run | Workers | Runs | Completed | Median jobs/s (range) | Median p50 / p95 / p99 (s) | Median drain (s) | CPU seconds | Peak worker RSS (MiB) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1.0 | 100 | 1 | 5 | 500/500 | 0.60 (0.56 to 0.89) | 91.41 / 161.03 / 164.67 | 165.75 | 145.47 | 243.6 |
| 2.0 | 100 | 1 | 5 | 500/500 | 5.26 (4.96 to 5.89) | 11.13 / 18.19 / 18.81 | 21.37 | 7.00 | 105.4 |
| 2.0 | 100 | 2 | 1 | 100/100 | 7.85 (7.85 to 7.85) | 8.07 / 12.18 / 12.59 | 14.76 | 10.05 | 207.6 |
| 2.0 | 100 | 4 | 1 | 100/100 | 8.10 (8.10 to 8.10) | 7.91 / 11.59 / 11.96 | 13.78 | 15.53 | 412.8 |
| 2.0 | 100 | 8 | 1 | 100/100 | 7.65 (7.65 to 7.65) | 8.57 / 12.60 / 12.81 | 14.47 | 28.73 | 823.0 |
| 2.0 | 1000 | 4 | 1 | 1000/1000 | 8.88 (8.88 to 8.88) | 56.50 / 106.57 / 111.18 | 136.20 | 56.89 | 415.2 |

In this local backlog, the one-worker median was **8.71×** the baseline throughput. Median run p95 was **88.7% lower**. Baseline n=5 and 2.0 n=5.

The host ran native Windows workers and loopback PostgreSQL 16 and Moto 5.1.22. The Windows 11 host had 16 logical processors and 15.72 GiB RAM. The measurements include startup and share a workstation with normal background activity and some validation runs. Single runs do not estimate variability. The 10,000-job workload was excluded to limit emulator memory growth and runtime.

## Release dependency comparison

- 1.0 worker with its own pinned dependencies completed 100/100 jobs at 1.10 jobs/s. Backlog p95 was 86.23 seconds and peak worker RSS was 243.4 MiB.
- 2.0 worker with its own pinned dependencies completed 100/100 jobs at 6.65 jobs/s. Backlog p95 was 14.37 seconds and peak worker RSS was 107.6 MiB.

This is one preloaded worker run per version using each version's own dependencies. It excludes API submission, frontend delivery and AWS networking.

A separate native API pair used two multipart batches of five distinct resize inputs per version. Timing includes worker startup, building the fixture batches and submitting them through HTTP. Each version ran once.
- 1.0 completed 10/10 API jobs in 10.06 seconds. Backlog p95 was 10.03 seconds.
- 2.0 completed 10/10 API jobs in 4.47 seconds. Backlog p95 was 4.46 seconds.

## Recovery and cache

- Crash completed 1/1 jobs in 6.14 seconds with 1 visible result object.
- Duplicates completed 5/5 jobs in 3.99 seconds with 5 visible result objects.
- Queue outage completed 5/5 jobs in 28.59 seconds with 5 visible result objects.
- Database error completed 5/5 jobs in 10.30 seconds with 5 visible result objects.
- Cache completed 5/5 jobs in 6.44 seconds with 1 visible result object. 4 jobs reused the first result. Cold processing took 0.679 seconds, and the cached median was 0.034 seconds.

The database scenario injects one claim error. Database heartbeat and commit failures were also tested against isolated PostgreSQL. A full database outage recovery time was not measured.

## Image quality

- JPEG compression covered 12 encodes. Median source-to-output ratio was 1.53× and median luminance SSIM was 0.9961.
- JPEG met 5/12 Smart Fit size targets.
- WEBP compression covered 12 encodes. Median source-to-output ratio was 2.81× and median luminance SSIM was 0.9930.
- WEBP met 8/12 Smart Fit size targets.

## Frontend

- Desktop sign-in median FCP was 160 ms (156 to 344 ms) and median load was 68 ms across 5 fresh contexts.
- Simulated mobile sign-in median FCP was 2448 ms (2280 to 2540 ms) and median load was 1930 ms across 5 fresh contexts.
