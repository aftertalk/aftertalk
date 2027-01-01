# web

The Next.js half of Aftertalk: every page, login, access control, all database
work and the job queue. See the root README for the split between web and engine.

## Run, test, lint

From the repo root:

```sh
corepack enable && pnpm install
docker compose -f docker-compose.dev.yml up -d postgres   # Postgres on 127.0.0.1:5433
pnpm --filter web dev          # http://localhost:3000 (needs the env vars of .env.example)
pnpm --filter web test         # Jest; each worker gets its own copy of the test database
pnpm --filter web lint
pnpm --filter web typecheck
pnpm --filter web format       # prettier
```

The end-to-end test (`tests/e2e/compose.spec.ts`, Playwright) drives all three services in a
browser: `/setup`, two-factor sign-in, provider connections, an upload, the result, a quote and
"Process again". It needs a database without users, so remove the volumes first:

```sh
docker compose -f docker-compose.dev.yml down -v
docker compose -f docker-compose.dev.yml up -d --build --wait
pnpm exec playwright install chromium   # once
pnpm test:e2e
```

`E2E_BASE_URL` (default `http://localhost:3000`) must equal web's `PUBLIC_URL`, and `E2E_COMPOSE`
(default `docker compose -f docker-compose.dev.yml`) is the command the test reads web's log
with, for the setup token. `down -v` also deletes the dev database that Jest uses; it is created
again on the next start.

## Layout

```
app/              routes (App Router); app/(ee)/ is reserved for the commercial fork
app/api/          route handlers (health, upload, auth, export, audio)
app/internal/     the engine's two callbacks: /internal/jobs/:id/progress and /result
components/ui/    shared UI components, copied from the cloud app unchanged
i18n/             next-intl config; constants.ts holds every message key
messages/         en.json and pl.json (English is the default)
ee/               extension stubs the commercial fork replaces; never edit them here
lib/db/           Postgres pool and Drizzle; schema and migrations from phase 1
lib/jobs/         the job queue: tick, dispatch, stall check, retry, storing a result
lib/engine/       signing.ts (HMAC of every request to and from the engine) and the generated client
lib/log.ts        JSON logs with a fixed set of fields
lib/format.ts     number, date and duration formatting in the app's language
env.ts            validated environment variables
test/             Jest database setup
```

## Job queue

A call is processed by a row in `jobs`. `instrumentation.ts` starts a timer that runs
`lib/jobs/tick.ts` every 10 seconds; an upload, "Process again" and a stored result run it once
more straight away. A tick does two things:

1. **Stall check**: a `sent` job with no heartbeat for 3 minutes (or running for 4 hours) becomes
   `superseded`, and `retryOrFail` queues the next attempt (3 at most, after 1 and 10 minutes).
2. **Dispatch**: queued jobs go to the engine's `POST /jobs`, oldest first, while fewer than
   `ENGINE_MAX_CONCURRENT_JOBS` are `sent`. The request carries the project's settings and the
   decrypted provider keys; `jobs.request` keeps it without the keys.

The engine answers through `app/internal/jobs/[jobId]/progress` (heartbeat) and `.../result`.
Both are outside the session check and accept only a request signed with
`ENGINE_CALLBACK_SECRET` (`lib/engine/signing.ts`). The result route validates the body with the
generated zod schema and `lib/jobs/validate-result.ts`, then stores it in one transaction
(`lib/jobs/store-result.ts`). The rules are the "Job flow" section of the spec.

## Rules

- **All database access goes through Drizzle in `lib/db/`.** The engine never
  touches Postgres.
- **Every server action and route checks access** with `lib/access.ts`
  (phase 1). The proxy only checks that a session cookie exists.
- **User-facing text** goes in both `messages/pl.json` and `messages/en.json`,
  referenced through `i18n/constants.ts`.
- **Logging** only through `lib/log.ts`; never log transcript text, provider
  responses or keys.
- **The engine client** in `lib/engine/generated/` is generated with Orval from
  `apps/engine/openapi.json` (`pnpm --filter web generate`, config in
  `orval.config.ts`); never edit it by hand. It includes the engine's provider
  connection, usage and transcript types. CI fails when it is out of date.
- **Commercial code** goes only in the private fork, under `ee/` and `app/(ee)/`.
