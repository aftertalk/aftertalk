# aftertalk

The Python half of Aftertalk: a library, the `aftertalk` command, and the
HTTP server web calls. It has no database. Web sends a signed job (`POST /jobs`), the engine reads the audio
from the shared `/data` volume, runs the pipeline, and posts the result back
to web. See the root README for the split between web and engine.

## Run, test, lint

From the repo root (every uv command uses `--project apps/engine`):

```sh
uv sync --project apps/engine
uv run --project apps/engine pytest apps/engine
uv run --project apps/engine ruff check apps/engine
uv run --project apps/engine ruff format apps/engine

# local server on :8000 (needs ENGINE_CALLBACK_SECRET)
ENGINE_CALLBACK_SECRET=dev uv run --project apps/engine --extra server aftertalk serve
```

`POST /jobs` answers 503 until a pipeline is wired to jobs (phase 4). For development set
`ENGINE_STUB_PIPELINE=1`: every job then sends heartbeats and returns the fixed result in
`assets/fixed-result.json`, without reading audio or calling a provider. `src/aftertalk/api/README.md`
describes the routes, the signature and the callbacks.

Or the whole stack: `docker compose -f docker-compose.dev.yml up -d --build`.

## Transcribe from the command line

```sh
aftertalk transcribe call.mp3 --format md                  # one mixed track
aftertalk transcribe call.wav --channels split --format md # one speaker per channel
```

`--channels split` treats a two-channel file as two speakers: channel 0 is the customer and channel 1 the agent by
default. Set them with `--speakers Customer,Agent` and `--roles customer,agent` (two values, channel 0 first; a
label defaults from its role). `--speakers` and `--roles` only work with `split`; otherwise the command exits 2. A file
that does not have two channels is mixed, with a warning on stderr.

Split needs voice detection, the `[audio]` extra: `pip install 'aftertalk[audio]'`, or in this repo
`uv sync --project apps/engine --extra audio`. Without it `--channels split` on a two-channel file exits 2 (a mono file is mixed and does not need it). It sends one request per speech
segment, which can be hundreds for a 30-minute call, so check your provider's rate limits. A hallucination filter
drops likely filler; `--format json` reports the count as `dropped_segments`, and stderr says it too. Formats:
`text`, `md`, `vtt`, `srt`, `json`. Details and limits: `docs/providers.md`.

A mixed track has one speaker unless you add a diarization connection. With `diarization:` in the connections file,
`transcribe` identifies the speakers of mixed audio on its own:

```yaml
diarization:
  api_key: ${PYANNOTE_API_KEY}   # pyannote.ai; base_url defaults to https://api.pyannote.ai/v1
```

This uploads the whole recording to pyannote.ai, and stderr says so (`identifying speakers (uploading the recording to
<host>)`). `--no-diarize` turns it off; `--diarize` without a connection exits 2. A real `--channels split` (a
two-channel file) never diarizes; split's fallback to a mixed track does. Speakers come out as "Speaker 1", "Speaker
2"..., with no roles, and `source.diarized` in the JSON is true. When it was skipped (the speech provider gave no
timestamps, the recording is over the diarization limits, or no speakers were found) stderr says why and the file has one
speaker. A two-channel file that was mixed and diarized gets a hint to use `--channels split`. Costs, limits and the
flow: `docs/providers.md`.

## Layout

```
src/aftertalk/
  cli.py       the `aftertalk` command (Typer)
  audio/       decode, cut into windows, voice detection, encode for providers (PyAV)
  assets/      bundled test clip (test-2s.wav), the stub's result (fixed-result.json)
  render.py    a transcript as text, Markdown, WebVTT or SRT
  models/      data models and error codes shared with web (through openapi.json)
  config/      the CLI connections file (~/.aftertalk/connections.yaml)
  api/         HTTP: app, job contract (OpenAPI), signing and callbacks, running jobs, stub pipeline
  pipeline/    a file to a transcript: windows, stitching, filter, turns, speakers
  steps/       reserved for analyses and quotes (empty)
  providers/   speech, diarization and LLM adapters
  pii/         pattern rules, name detector, redaction
  logging.py   JSON logs with a fixed set of fields
  settings.py  environment variables (pydantic-settings)
scripts/       export_openapi.py, make_test_audio.py
docs/          providers.md: which speech and LLM servers work
tests/unit/    one test file per module
tests/contract/ committed openapi.json must match the code; request and result round trip
openapi.json   generated; web's client is built from it
```

Each folder's README says what goes in it and which spec items describe it.

## Rules

- **Contract changes**: edit `api/contract.py`, run
  `uv run --project apps/engine python apps/engine/scripts/export_openapi.py`,
  commit `openapi.json` in the same PR. CI fails if they differ.
- **Model changes**: models web needs before an endpoint uses them are listed in
  `api/shared_models.py`. After changing `models/` or `api/`, run `export_openapi.py`
  and `pnpm --filter web generate`, and commit `openapi.json` and `apps/web/lib/engine/generated/`.
- **Logging**: only through `aftertalk.logging.log`, which accepts only
  `job_id`, `call_id`, `project_id`, `user_id`, `attempt`, `step`,
  `error_code`, `duration_ms`. Never log provider responses, transcript text
  or keys.
- **Providers**: settings and keys arrive in each job request (or, for the
  CLI, from the connections file); nothing is stored. Torch comes from the CPU-only index.
- **Extras**: the base install has no torch. `[server]` FastAPI, `[audio]`
  voice detection, `[pii]` name detection, `[anthropic]` and `[google]` LLM
  SDKs, `[local]` and `[youtube]` are placeholders for M2 and M7, `[all]`.
- **Spec**: `design_draft.md` and `decisions.json` in the private repo
  `aftertalk/aftertalk-spec`; engine items are 57-77.
