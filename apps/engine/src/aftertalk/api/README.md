# api

HTTP surface of the engine. Spec: items 58-61 and 78.

- `app.py`: the FastAPI app. `GET /healthz` and `POST /jobs`.
- `contract.py`: Pydantic models of the job request, the heartbeat and the result. The OpenAPI schema
  that web's client is generated from.
- `callback.py`: signing and checking, the heartbeat, the result sender with its resend schedule.
- `jobs.py`: the running jobs, one asyncio task per `job_id`, in memory only.
- `stub_pipeline.py`: a stand-in pipeline that returns `assets/fixed-result.json` (see below).
- `shared_models.py`: models added to the OpenAPI schema before an endpoint uses them.

## POST /jobs

Web sends a `JobRequest`. The checks run in this order:

| Answer | When | Body |
| --- | --- | --- |
| 401 | a signature header is missing or malformed, the timestamp is more than 5 minutes off, or the signature is wrong | `{"detail": "Bad signature"}` |
| 422 | the signed body is not a valid `JobRequest` | `{"detail": [{"loc", "msg", "type"}]}`, never the input |
| 503 | the engine has no pipeline (the stub is off) | `{"detail": "No pipeline is available"}` |
| 409 | a job with this `job_id` is running | `{"detail": "Job is already running"}` |
| 202 | the job started | `{"job_id": "..."}` |

The signature is checked over the raw bytes before the body is parsed, so an unsigned request gets 401
whatever its body is. A finished or cancelled job is forgotten, so web may send the same `job_id` again.
When the server stops, running jobs are cancelled and send no result.

## Signing

Both directions use the same two headers:

- `X-Aftertalk-Timestamp`: Unix seconds.
- `X-Aftertalk-Signature`: lowercase hex HMAC-SHA256 of the bytes `{timestamp}.{METHOD}.{path}.{raw body}`,
  keyed with `ENGINE_CALLBACK_SECRET`. `path` is the URL path alone (`/jobs`,
  `/internal/jobs/<id>/result`); the body is exactly the bytes sent.

`tests/unit/test_callback.py` holds a test vector that web's tests share.

## Callbacks to web

- Heartbeat: `POST {WEB_URL}/internal/jobs/{job_id}/progress` with `{job_id, step}`, at the start of each
  step and every 30 seconds until the job's task ends. On 409 or 404 the job is cancelled and sends no
  result. A connection error, a timeout or any other status is ignored.
- Result: `POST {WEB_URL}/internal/jobs/{job_id}/result` with a `JobResult`. Any 2xx or 4xx ends it. After
  a connection error, a timeout or a 5xx it is sent again after 2, 10, 30 and 120 seconds, then every
  5 minutes, for up to one hour; then the engine logs it and gives up. Every send has a fresh timestamp
  and signature. Heartbeats go on during this time, and a 409 or 404 stops the resending.
- An exception inside a job does not stop the server: it is logged (`job_id`, `attempt`, `step`,
  `error_code`) and web gets a `failed` result with code `internal` and the step that was running.

## The stub pipeline

No real pipeline is wired to jobs yet (phase 4). With `ENGINE_STUB_PIPELINE=1` every job walks the step
names of `assets/fixed-result.json`, sends a heartbeat at each, and returns that result with the
request's `job_id` and `attempt`, only the analyses the request asked for, call reasons from the
request's taxonomy and scorecard answers for the request's fields. It reads no audio and calls no
provider. `docker-compose.dev.yml` turns it on; `docker-compose.yml` does not. Without the flag
`POST /jobs` answers 503.

`assets/fixed-result.json` is a copy of `tests/fixtures/fixed-result.json` at the repo root (web's tests
read that one). A contract test fails when the two differ.
