# API reference

Send multipart requests to `POST /api/v1/jobs` with the existing `files` field and a JSON string in `operation`. The response is still `202 {"jobs":[...]}`. Existing get, retry and signed download endpoints work for these jobs.

| Operation | Example operation JSON |
| --- | --- |
| Smart Fit | `{"name":"smart_fit","width":1200,"height":900,"format":"webp","target_bytes":250000,"quality":90,"min_quality":50}` |
| Smart Compress, quality mode | `{"name":"smart_compress","format":"jpeg","quality":88}` |
| Smart Compress, target-size mode | `{"name":"smart_compress","format":"webp","target_bytes":150000,"quality":90,"min_quality":55}` |
| Creator Studio | `{"name":"creator_studio","presets":[{"label":"Square","width":1080,"height":1080,"format":"jpeg"},{"label":"Preview","width":640,"height":480,"format":"webp"}]}` |
| Workflow Builder | `{"name":"workflow","steps":[{"name":"jpeg_to_png"},{"name":"grayscale"},{"name":"resize","width":640}]}` |

Smart Fit and Creator Studio preserve aspect ratio. The default `fit: "contain"` treats width and height as bounds. For exact dimensions, `fit: "pad"` adds a border and `fit: "crop"` center-crops. Crop fails if exact dimensions would require upscaling. Formats are `jpeg`, `png` and `webp`. Target-size mode tries at most six descending JPEG or WebP quality settings and keeps the highest successful sample. PNG uses one lossless encode and ignores quality controls. If no sample meets the target, the job is marked `FAILED` with an explanation in `error_message`. It has no downloadable result.

Creator Studio takes one upload and one to four inline presets. Jobs share the stored original, have independent status and retry behavior, and expose `preset_label`. Workflows take one to four ordered legacy operations. The API validates the input format for each conversion in order. Each step consumes the preceding step's encoded output, so a workflow can include multiple lossy encodes.

New results add `result_metadata` with `bytes`, `format`, `width`, `height` and optional encoder `quality`, plus `cache_hit`. Cache lookup for both legacy and advanced operations is scoped to the same user, source SHA-256, canonical parameters and processing version. The worker verifies the cached object's metadata and size. A missing result is recomputed. Duplicate submissions still create independent jobs and store their uploads.

`GET /api/v1/jobs` retains a JSON array and accepts `q` for case-insensitive literal filename search, `status`, `operation`, `limit` from 1 to 100 and `offset` from 0 to 10000. When more results exist, use `X-Next-Offset` for the next request. Results are ordered by creation time and job ID. New submissions can shift offset-based pages.

`GET /api/v1/admin/metrics` requires a bearer token for an account whose UUID appears in the `ADMIN_USER_IDS` JSON environment array. The default array is empty. In local Compose, set `LOCAL_ADMIN_USER_IDS` to the JSON array and recreate the API container. Use the ID returned by `GET /api/v1/auth/me`. The metrics endpoint returns a PostgreSQL and SQS snapshot, including actual completions, cache hits and processing p95 for the last 15 minutes. SQS depth is approximate and is null if the SQS query fails. Account email addresses do not confer admin access.

The defaults allow 16 pending jobs, 24 accepted jobs per rolling minute and 120 per rolling day per account. Each preset output and accepted manual retry counts against the quota. The API returns 429 when a limit would be exceeded. The upload limits remain five files, 10 MiB per file and 12 MiB per batch. Advanced inputs are generally limited to 8 megapixels or the configured image limit, whichever is lower. Smart Fit Contain accepts eligible JPEGs up to 24 MP when the requested output allows decoder downsampling. An unsupported input or output box returns 422 before any jobs are persisted. See [source limits and measurement setup](source-resolution.md). Encoded output is limited to 12 MiB. Advanced encoding has a 35-second subprocess timeout and a 30-second internal budget.

Apply Alembic through `0006_auth_rate_limits` (including `0005_product_jobs`) before starting the updated API and workers. It adds result and cache fields plus a quota ledger. It also allows Creator Studio jobs to share an original. Existing rows are readable without a cache backfill. Downgrading to the previous schema requires resolving shared input references first. Stop older workers before accepting the new operation types.


## Smart Fit failure classification

Targets below the mandatory container structure are impossible in that format. Crop also fails when exact output dimensions would require upscaling. A bounded-search failure means CloudFlow did not find an acceptable output among the attempted encodes. It does not establish a format-wide lower bound. Time-budget failures are reported separately.

A follow-up benchmark swept every integer quality from 50 through 90 for all 11 missed targets. None met its target with the same pixels, format and encoder settings. Changing dimensions, format or encoding settings remains a separate experiment. See the [sweep results](../benchmarks/phase6/results/fit-failure-sweep.csv) and [reproduction script](../benchmarks/phase6/fit_failures.py).
