# Self-hosting

How to run Aftertalk on your own server, keep it safe and keep it running. For
what the parts are and how they talk, see [architecture.md](architecture.md).

> **Before the first release.** Calls cannot be processed yet: until the
> processing pipeline is merged, the engine refuses every job and each upload
> ends as failed. No images are published either, so `docker compose pull`
> does not work; build them yourself (see
> [Without published images](#without-published-images)). Installing, HTTPS,
> backups and account recovery below work today.

## What you need

- **A Linux server with an x86-64 processor.** The images are built for
  `linux/amd64` only; ARM servers (AWS Graviton, Ampere, Apple silicon) are not
  supported yet. No GPU is needed.
- **Docker Engine with Compose 2.24 or newer.** Check with `docker compose version`.
- **Disk.** Plan for 15 GB for the images. One version takes about 5 GB, most
  of it the engine, which carries the name detection model used for
  redaction, and an upgrade holds two versions until you remove the old one
  (see [Upgrades](#upgrades)). The exact sizes of each version are in its
  release notes. Recordings, the database and backups come on top: recordings
  are kept as uploaded, up to 500 MB each, until the call is deleted. A 20 GB
  disk is too small for real use; start from about 40 GB, or keep `/data` on a
  separate volume.
- **Memory and CPU.** Not measured yet. The figures for a 4-hour two-channel
  call will be here before the first release. By default the engine works on
  two jobs at once (`ENGINE_MAX_CONCURRENT_JOBS`).
- **A speech-to-text and a language-model provider.** A hosted API key, or a
  server on your own network. See [Bring your own models](../README.md#bring-your-own-models).

## Install

Aftertalk runs as three containers: `postgres`, `engine` and `web`. Only `web`
is published, on port 3000.

```sh
git clone https://github.com/aftertalk/aftertalk.git && cd aftertalk
cp .env.example .env
chmod 600 .env
```

In `.env`, set `PUBLIC_URL` to the address people will type into the browser,
and replace every `change-me`. The four secrets are generated like this:

```sh
openssl rand -hex 32      # POSTGRES_PASSWORD (hex: it goes into a URL, where / breaks it)
openssl rand -base64 32   # BETTER_AUTH_SECRET
openssl rand -base64 32   # SECRETS_KEY (must be exactly 32 bytes, base64)
openssl rand -base64 32   # ENGINE_CALLBACK_SECRET
```

Then start it:

```sh
docker compose up -d --wait
docker compose logs web | grep "setup token"
```

Open `PUBLIC_URL`. The first visit opens `/setup`, which asks for that token.
It creates the owner account, an organisation and a first project. The page
disappears once the owner exists. Turn on two-factor sign-in when it is
offered.

Then, in the organisation's **Providers** page, add a speech-to-text and a
language-model connection. In the project's **Configuration**, pick them under
**Providers**. Uploads open once both are chosen.

### Settings

`.env` holds infrastructure settings only. Providers, scorecards, call reasons
and languages are set in the app. Each variable is explained in
[.env.example](../.env.example).

| Variable | What it does |
| --- | --- |
| `AFTERTALK_VERSION` | The image version to run, such as `0.1.0` |
| `POSTGRES_PASSWORD` | Password of the bundled Postgres |
| `PUBLIC_URL` | The address in the browser. Web refuses uploads from any other origin, and password reset links use it |
| `BETTER_AUTH_SECRET` | Signs sessions. Changing it signs everyone out |
| `SECRETS_KEY` | Encrypts provider API keys in the database. **Losing it means entering every key again** |
| `ENGINE_CALLBACK_SECRET` | Signs requests between web and the engine |
| `TRUSTED_PROXIES` | The address range of your reverse proxy, so sign-in rate limits see real client addresses (see [HTTPS](#https)) |
| `ENGINE_MAX_CONCURRENT_JOBS` | How many calls are processed at once. Default 2 |
| `PROVIDER_HOST_ALLOWLIST` | Host names a provider address may use. Empty means any host |
| `BLOCK_PRIVATE_ADDRESSES` | Engine: refuse provider addresses on private, loopback or link-local networks. Default off |
| `PROVIDER_PROXY` | Engine: an HTTP proxy for every provider call. Cannot be combined with `BLOCK_PRIVATE_ADDRESSES` |
| `LOG_LEVEL` | Engine log level: `debug`, `info`, `warning` or `error` |

Provider addresses are called from inside the Docker network, so they can point
at machines on your network. When the people who add provider connections
should not be able to reach those, set `PROVIDER_HOST_ALLOWLIST` to the hosts
you use, or `BLOCK_PRIVATE_ADDRESSES=true` if all your providers are on the
internet. The last two settings are not in `.env.example`; add them to `.env`
when you need them.

## HTTPS

`docker compose up` serves plain HTTP on port 3000. Passwords and two-factor
codes would cross the network readable. Put a reverse proxy with TLS in front
of web and stop publishing port 3000.

With Caddy, which gets and renews the certificate itself, copy
[docker/Caddyfile.example](../docker/Caddyfile.example) to `Caddyfile` next to
`docker-compose.yml`, replace the host name, and create
`docker-compose.override.yml` beside them:

```yaml
services:
  web:
    ports: !reset []   # reachable only through Caddy
  caddy:
    image: caddy:2
    restart: unless-stopped
    ports:
      - '80:80'
      - '443:443'
      - '443:443/udp'
    volumes:
      - ./Caddyfile:/etc/caddy/Caddyfile:ro
      - caddy_data:/data
      - caddy_config:/config
    depends_on:
      - web

volumes:
  caddy_data:
  caddy_config:
```

The host name must point at the server, and ports 80 and 443 must be open for
the certificate. Docker Compose reads the override file on its own.

In `.env`, set `PUBLIC_URL` to the HTTPS address. Set `TRUSTED_PROXIES` to the
address range of the Docker network Caddy shares with web; once the stack is
running, this prints it:

```sh
docker network inspect aftertalk_default --format '{{(index .IPAM.Config 0).Subnet}}'
```

The range can change when the network is recreated, for example after
`docker compose down`, so check it again then. Apply both changes:

```sh
docker compose up -d --wait
```

The example Caddyfile answers 404 for `/internal/*`. Those routes are only for
the engine, which reaches web directly. They also check a signature, so this
is a second lock, not the only one.

## Model servers on your own network

The engine calls the providers from inside its container, so `localhost` there
is the container, not your server. For a model server running on the Docker
host, use `http://host.docker.internal:<port>/v1` as the provider address. On
Linux, add this to `docker-compose.override.yml` so the name exists:

```yaml
services:
  engine:
    extra_hosts:
      - 'host.docker.internal:host-gateway'
  web:
    extra_hosts:
      - 'host.docker.internal:host-gateway'
```

Web needs it too: it asks the provider for the models it offers, to suggest
them in the project's provider settings.

## Backups

Everything Aftertalk keeps is in three places:

| What | Where | Holds |
| --- | --- | --- |
| Database | Docker volume `aftertalk_pgdata` | Accounts, settings, transcripts with the original words, analyses, encrypted provider keys |
| Files | Docker volume `aftertalk_data` | Recordings, and the transcript cache once processing is merged |
| `.env` | Next to `docker-compose.yml` | `SECRETS_KEY`, without which the stored provider keys cannot be read |

Back up all three. A backup holds the unredacted transcripts and every
recording, so store it as carefully as the server.

```sh
umask 077   # the backup files are readable by you only
docker compose exec -T postgres pg_dump -U aftertalk -d aftertalk --format=custom > aftertalk-db.dump
docker run --rm -v aftertalk_data:/data:ro alpine tar czf - -C /data . > aftertalk-data.tar.gz
cp .env aftertalk.env
```

The database dump is consistent on its own. For a dump and a file archive that
match exactly, stop uploads first with `docker compose stop web engine`, and
start them again afterwards.

**Deleted calls stay in older backups** until those backups are deleted.
Delete or rotate them on the schedule your privacy policy promises.

### Restore

On a new server, or to replace what is there (the `volume rm` line deletes the
current data):

```sh
docker compose down
docker volume rm aftertalk_pgdata aftertalk_data
cp aftertalk.env .env
docker compose up -d --wait postgres
docker compose exec -T postgres pg_restore -U aftertalk -d aftertalk --no-owner < aftertalk-db.dump
docker run --rm -i -v aftertalk_data:/data alpine tar xzf - -C /data < aftertalk-data.tar.gz
docker compose up -d --wait
```

Restore with the same `.env`: another `SECRETS_KEY` leaves the provider keys
unreadable. Behind Caddy, check `TRUSTED_PROXIES` again afterwards (see
[HTTPS](#https)).

## Upgrades

1. Back up (see above).
2. Read the release notes of every version between yours and the new one.
3. Set `AFTERTALK_VERSION` in `.env` to the new version.
4. Run:

   ```sh
   docker compose pull
   docker compose up -d --wait
   ```

Web applies database changes each time it starts, before it serves anything.
There is no downgrade: to go back, restore the backup taken before the
upgrade.

The old images stay on disk until you remove them. Once the new version
works, delete them by version (`docker image prune -a` would also delete the
unused images of everything else on the server):

```sh
docker image rm ghcr.io/aftertalk/aftertalk-web:OLD ghcr.io/aftertalk/aftertalk-engine:OLD
```

## Locked out

Aftertalk sends no email, so a forgotten password or a lost two-factor device
is fixed on the server:

```sh
docker compose exec web node reset-owner.js [--email you@example.com] [--reset-2fa]
```

Without `--email` it picks the owner. It replaces the password at once, so the
old one stops working even if the link is never used. It prints a password
reset link that works once, for one hour, signs the user out everywhere and,
with `--reset-2fa`, turns their two-factor sign-in off. Open the link from a
browser that can reach `PUBLIC_URL`.

## What leaves your server

- **To your providers:** the recording goes to the speech-to-text provider,
  and the transcript goes to the language model, with names and other
  personal data masked once redaction is merged. With speaker separation on,
  the recording also goes to pyannote.ai. Pick providers on your own network
  to keep everything in house.
- **Nothing else.** The running app sends no telemetry and contacts no
  address you did not enter as a provider. Building the images yourself
  downloads packages and fonts once, at build time.

Provider API keys are stored encrypted in the database and sent to the engine
with each job over the internal Docker network. The engine never stores them,
and neither service logs them.

## Deleting data

- **Deleting a call, project or organisation** is permanent: there is no bin.
  The recording is removed with it.
- **Automatic deletion:** in a project's **Configuration**, under **General**,
  "Delete calls after (days)" deletes older calls. Web checks once an hour.
- Within the hour, web also removes recordings that no call refers to, such as
  those left by an interrupted deletion.

## Troubleshooting

```sh
docker compose ps                # all three should be "healthy"
docker compose logs -f web engine
```

Logs are JSON lines without transcript text, keys or provider answers, so they
can be shared when you ask for help.

- **Upload refused with "Forbidden":** `PUBLIC_URL` does not match the address
  in the browser.
- **The setup token is not in the log:** someone has already created the owner.
  Use `reset-owner.js` (see [Locked out](#locked-out)).
- **Sign-in rate limits hit everyone at once behind Caddy:** `TRUSTED_PROXIES`
  no longer matches the Docker network, which can get a new range after
  `docker compose down`. Check it again (see [HTTPS](#https)).

## Without published images

Until the first release, build the images on the server from the source you
cloned. `docker-compose.yml` then runs them as version `0.0.0`:

```sh
docker build -f docker/web.Dockerfile -t ghcr.io/aftertalk/aftertalk-web:0.0.0 .
docker build -f docker/engine.Dockerfile -t ghcr.io/aftertalk/aftertalk-engine:0.0.0 .
```

Leave `AFTERTALK_VERSION=0.0.0` in `.env`. Do not use
`docker-compose.dev.yml` on a server: it has fixed, public secrets.
