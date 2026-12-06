<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset=".github/assets/logo-dark.svg">
    <img src=".github/assets/logo-light.svg" alt="Aftertalk" width="280">
  </picture>
</p>

<p align="center">
  <b>Open-source call QA for support and contact-centre teams.</b><br>
  Transcripts, redaction and scorecards on your own server, with your own models.
</p>

<p align="center">
  <a href="https://aftertalk.co">Website</a> ·
  <a href="#quickstart">Quickstart</a> ·
  <a href="docs/architecture.md">Architecture</a> ·
  <a href="CONTRIBUTING.md">Contributing</a>
</p>

<p align="center">
  <a href="LICENSE"><img src="https://img.shields.io/badge/licence-AGPL--3.0-blue.svg" alt="Licence: AGPL-3.0"></a>
  <a href="https://github.com/aftertalk/aftertalk/actions/workflows/ci.yml"><img src="https://github.com/aftertalk/aftertalk/actions/workflows/ci.yml/badge.svg?branch=main" alt="CI status"></a>
</p>

<!-- At release, add here, full width, before the first heading:
     1. a "latest release" badge next to the two above;
     2. one product screenshot of a call page, light and dark, in the same
        <picture> pattern as the logo (.github/assets/call-light.png and
        call-dark.png);
     3. optionally a link to a short demo video.
     Then remove the status note below. -->

Upload a call recording and get a transcript with personal data redacted, a
summary, the call reason and a filled-in scorecard. Aftertalk runs on your
own server; recordings and transcripts stay in your database.

> **Status: pre-release.** On `main` you can sign in, set up, add providers
> and upload a call. Processing (transcript, redaction, scorecard) is being
> merged, so the features below describe the first release. There are no
> published images yet: the quickstart works from that release on. Until
> then, run from source (see [Development](#development)).

## Features

- **Transcript with speakers.** Stereo recordings give one speaker per
  channel; mono recordings are split by a speaker-separation provider.
- **Personal data redacted.** Names, phone numbers, addresses and similar
  data are detected and masked before the text is sent to the language
  model. Detection is automatic and can miss a name. Every time someone
  opens the original text or audio, it is logged.
- **Your scorecard.** Write your own questions and criteria; each call is
  answered against them.
- **Quotes you can check.** Every claim in a summary or a scorecard answer
  points to the place in the transcript it came from. A quote that cannot be
  found there is marked unverified and its text is not shown.
- **Summary, call reason and action items** for each call, with your own
  list of call reasons.
- **English and Polish** user interface. Calls can be in any language your
  speech model supports.
- **Your data stays yours.** Export a project's calls as JSON, and use the
  command line to transcribe a file or test a provider.

## Quickstart

You need Docker. No GPU is needed.

```sh
git clone https://github.com/aftertalk/aftertalk.git && cd aftertalk
cp .env.example .env   # replace every change-me; generate secrets with: openssl rand -base64 32
docker compose up -d
```

Open http://localhost:3000. The first visit opens `/setup`, which asks for a
one-time setup token printed in the web log (`docker compose logs web`) and
creates the owner account, the organisation and a first project. Then add
your speech and language-model connections in the settings and upload a
call.

Before you use it for real:

- **HTTPS.** Put a reverse proxy in front of the web service and set
  `TRUSTED_PROXIES`. There is a Caddy example in
  [docker/Caddyfile.example](docker/Caddyfile.example).
- **Backups.** Everything is in two Docker volumes: `pgdata` (the database)
  and `data` (audio and cache). Keep a copy of `SECRETS_KEY` too; without it
  the stored provider keys cannot be read.

<details>
<summary>Locked out?</summary>

Aftertalk sends no email, so a forgotten password is reset on the server:

```sh
docker compose exec web node reset-owner.js [--email you@example.com] [--reset-2fa]
```

It prints a reset link, signs the user out everywhere and, with
`--reset-2fa`, turns their two-factor authentication off.

</details>

## Bring your own models

Aftertalk ships no language or speech models and no keys. You connect
providers in the UI; keys are stored encrypted and sent to the engine only
with each job.

| Step | Works with |
| --- | --- |
| Speech to text | Any server with an OpenAI-compatible `/audio/transcriptions` endpoint: OpenAI, Groq, Azure OpenAI, or a local Whisper server (whisper.cpp, Speaches, vLLM, LocalAI) |
| Language model | Any OpenAI-compatible endpoint: OpenAI, Groq, Azure OpenAI, OpenRouter, LiteLLM, or a local model through Ollama or vLLM |
| Speaker separation (mono calls) | pyannote.ai |

With a local Whisper server and a local language model, stereo calls are
processed without any audio or text leaving your server. A model server on
the Docker host is not `localhost` from inside the engine container; use
`host.docker.internal` or add it to the compose network.

Servers expected to work, and what has been tested so far, are listed in
[apps/engine/docs/providers.md](apps/engine/docs/providers.md).

## Open source and commercial

Everything needed to process and review calls is in this repository, for one
organisation with one owner.

| | Open source (this repository) | Commercial |
| --- | --- | --- |
| Upload, transcription, redaction | ✓ | ✓ |
| Summaries, call reasons, scorecards, verified quotes | ✓ | ✓ |
| Your own providers and keys | ✓ | ✓ |
| JSON export and command line | ✓ | ✓ |
| Organisations and users | One organisation, one owner | Many, with roles and invitations |
| SSO and organisation audit log | | ✓ |
| Public API and webhooks | | ✓ |
| Phone-system integrations | | ✓ |
| Insights across calls | | ✓ |
| Hosting | You run it | We run it |

The commercial edition and the hosted service are at
[aftertalk.co](https://aftertalk.co).

## Development

Needs Node 24 with corepack, Python 3.13 with uv, and Docker.

```sh
corepack enable && pnpm install
docker compose -f docker-compose.dev.yml up -d --build   # all services from source
pnpm --filter web test        # Jest, against the dev Postgres on 127.0.0.1:5433
uv run --project apps/engine pytest apps/engine
```

The app is then at http://localhost:3000. How the two services fit together
is in [docs/architecture.md](docs/architecture.md).

## Support

Questions and bug reports go to
[GitHub issues](https://github.com/aftertalk/aftertalk/issues). The
open-source edition comes without a support commitment.

## Contributing

Issues and pull requests are welcome. Your first pull request asks you to
sign the [contributor licence agreement](CLA.md) with one comment. See
[CONTRIBUTING.md](CONTRIBUTING.md).

## Security

Report vulnerabilities privately, not in a public issue. See
[SECURITY.md](SECURITY.md).

## Licence

[AGPL-3.0](LICENSE). If you change Aftertalk and let other people use your
version over a network, the AGPL asks you to offer them your source code.
Commercial features are not in this repository and are licensed separately;
see [aftertalk.co](https://aftertalk.co).
