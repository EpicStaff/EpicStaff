# Makefile Commands Reference

All commands must be run from the **project root directory** (where `Makefile` lives).

The Makefile covers **local backend development only**: uv lockfiles and venvs,
Django management commands, and per-service test suites. Every target runs on the
host with the service's own venv interpreter (`src/<service>/.venv`) and the repo
root on `PYTHONPATH`, so it works regardless of which venv (if any) is active.

The Docker stack is **not** managed through make — run `docker compose` directly
from `src/` (see [Running the Docker stack](#running-the-docker-stack)).

---

## Table of Contents

- [Help](#help)
- [UV Dependency Management](#uv-dependency-management)
- [Local Django Development](#local-django-development)
- [Service Tests](#service-tests)
- [Running the Docker stack](#running-the-docker-stack)
- [User Management](#user-management)

---

## Help

### `make help`

Prints the quick-reference command list from `make_scripts/help.txt`. This is the
default goal, so plain `make` does the same.

```bash
make help
```

---

## UV Dependency Management

### `make uv-sync svc=<service>`

Create or refresh `src/<service>/.venv` from the service's `uv.lock`
(`uv sync --frozen --no-install-project --all-groups` — the same flags the Docker
builders use). `--frozen` makes a `uv.lock` that has drifted from `pyproject.toml`
fail instead of silently resolving to something the Docker build never saw.

Run this once per service before using its test target, and again after the lock
changes. The `svc` parameter is **required**.

| Parameter | Description |
|-----------|-------------|
| `svc` | Service directory under `src/`, e.g. `django_app`, `crew` |

```bash
make uv-sync svc=django_app
```

### `make uv-lock`

Regenerate `uv.lock` for **every** backend service that has a `src/*/pyproject.toml`.
Run after editing any service's dependencies. Does not upgrade pinned versions — it
only brings the lock back in line with `pyproject.toml`.

```bash
make uv-lock
```

### `make uv-lock-<service>`

Regenerate the lock for one service only.

```bash
make uv-lock-crew
```

### `make uv-lock-predefined`

Regenerate `src/sandbox_new/predefined-requirements.txt`: the hash-pinned third-party
dependencies of the shared packages every sandbox venv gets (`dotdict`,
`epicstaff_secrets`, `epicstaff_common`, `epicstaff_storage`). The sandbox manager image
downloads exactly these, so venvs are built without the network. Run after editing the
`dependencies` of one of those packages; `make uv-lock` runs it too. A dependency missing
from the file fails the `sandbox_new` image build.

```bash
make uv-lock-predefined
```

### `make uv-lock-system-venvs`

Regenerate `src/sandbox_new/system-venv-requirements/<venv>.txt`: the hash-pinned
dependencies of the libraries the sandbox's own venvs install (`SYSTEM_VENV_LIBS` in
`src/sandbox_new/manager/domain/models.py`: `file_extractor`, `audio_transcription`,
`builtin_tools`). The sandbox manager image downloads exactly these, so the manager builds
those venvs at startup without the internet. Run after changing a pin in `SYSTEM_VENV_LIBS`;
`make uv-lock` runs it too. A pin missing from the files fails the `sandbox_new` image build.

```bash
make uv-lock-system-venvs
```

---

## Local Django Development

Working directory: `src/django_app`

### `make django-makemigrations`

Run `manage.py makemigrations`. Pass extra arguments via `ARGS`.

| Parameter | Description |
|-----------|-------------|
| `ARGS` | Optional arguments forwarded to `makemigrations` |

```bash
# Create migrations for all apps
make django-makemigrations

# Create migrations for a specific app
make django-makemigrations ARGS=tables

# Create an empty migration
make django-makemigrations ARGS="tables --empty"
```

### `make django-migrate`

Run `manage.py migrate`. Pass extra arguments via `ARGS`.

| Parameter | Description |
|-----------|-------------|
| `ARGS` | Optional arguments forwarded to `migrate` |

```bash
# Apply all pending migrations
make django-migrate

# Migrate a specific app
make django-migrate ARGS=tables

# Roll back to a specific migration
make django-migrate ARGS="tables 0010"
```

`migrate` neither grants the service database roles their table privileges nor applies
the built-in roles — in Docker, `entrypoint.sh` runs `apply_service_grants` and then
`seed_builtin_roles` right after it. Running Django locally, follow it with
`make django-manage CMD="apply_service_grants"` and
`make django-manage CMD="seed_builtin_roles"` (see
[CREWDB_ENTRYPOINT.md](db/CREWDB_ENTRYPOINT.md) and
[DEV_rbac_backend_guide.md](rbac/DEV_rbac_backend_guide.md) §2.2).

### `make django-manage CMD=<command>`

Run any arbitrary Django management command via `CMD`.

| Parameter | Description |
|-----------|-------------|
| `CMD` | Full management command string (without `manage.py`) |

```bash
# Open the Django shell
make django-manage CMD=shell

# Create a superuser
make django-manage CMD=createsuperuser
```

### `make django-model-catalog` / `make django-model-catalog-check`

Rebuild or check the AI model catalog.


`src/django_app/ai_models/data/catalog.json` holds the models and settings the AI Models
page offers. It is built from the pinned LiteLLM release and the hand-written
`ai_models/data/parameter_registry.yaml`. Rebuild it after you upgrade LiteLLM or edit
the registry, and commit both files together:

```bash
# Rewrite catalog.json and print what changed (models added/removed, settings, drafts)
make django-model-catalog

# Write nothing; list what keeps catalog.json from being complete and current, exit 1 on any error
make django-model-catalog-check
```

Both targets set the two variables `build_model_catalog` refuses to run without, so the
catalog always comes from the model list bundled with the pinned LiteLLM, never from
LiteLLM's GitHub. Running the command through `make django-manage` needs them on the
command line yourself:

- `LITELLM_LOCAL_MODEL_COST_MAP=True` stops LiteLLM from downloading its model list on import.
- `LITELLM_MODEL_COST_REFRESH_ENABLED=False` turns off EpicStaff's daily refresh of that list.

A setting LiteLLM reports that the registry does not describe is added as a draft;
describe it under `parameters` or list it under `hidden`. The CI job
`model-catalog-check` runs the `--check` form and fails the PR while a draft is left or
`catalog.json` is out of date.

### `make django-tests ARGS=<pytest-args>`

Run the Django test suite with `pytest`. **Always** use this instead of running
`pytest` directly (bare `pytest` picks the wrong interpreter and fails on imports).

Requires Postgres to be running (start the stack with `docker compose`).

| Parameter | Description |
|-----------|-------------|
| `ARGS` | Optional pytest args — a test path, `-k <keyword>`, `-q`, `-x`, etc. |

```bash
# Full suite
make django-tests

# A single file
make django-tests ARGS="tests/api_tests/quickstart_test.py -v"

# Filter by keyword
make django-tests ARGS="-k surface"
```

---

## Service Tests

### `make <service>-tests ARGS=<pytest-args>`

Run a service's test suite with `pytest`. A target exists for every uv-managed
service under `src/` except `django_app` (which uses `django-tests`), so a new service
gets one automatically: `crew-tests`, `agent-tests`, `sandbox-tests`,
`knowledge_new-tests`, `realtime-tests`, `webhook-tests`, and so on. Same `ARGS`
convention as `make django-tests`. CI runs `crew-tests`, `agent-tests`, and
`sandbox-tests`.

```bash
make crew-tests
make agent-tests ARGS="-k my_test"
```

---

## Running the Docker stack

There is **one** compose file (`src/docker-compose.yaml`) and **one** env file
(`src/.env`). Run every command from `src/`:

```bash
cd src
docker compose -f docker-compose.yaml --env-file ./.env up -d            # start
docker compose -f docker-compose.yaml --env-file ./.env up -d --build crew  # rebuild one service
docker compose -f docker-compose.yaml --env-file ./.env logs -f django_app  # tail logs
docker compose -f docker-compose.yaml --env-file ./.env down             # stop
```

### External volumes and network

The compose file declares `sandbox_venvs`, `crew_pgdata`, `media_data`,
`opensearch_data`, `rustfs_data` and `mcp-network` as `external: true`, so Compose will
not create them. Create them once per machine (with your `INSTANCE_PREFIX` in front of each
volume name if you set one):

```bash
docker volume create sandbox_venvs
docker volume create crew_pgdata
docker volume create media_data
docker volume create opensearch_data
docker volume create rustfs_data
docker network create mcp-network
```

`docker compose down -v` does **not** delete the external volumes: the main database
(`crew_pgdata`), uploaded media (`media_data`), sandbox environments (`sandbox_venvs`),
the audit index (`opensearch_data`) and the storage service's files (`rustfs_data`:
Storage files, knowledge collection documents, avatars and uploaded plugin packages).
Remove one explicitly with `docker volume rm <name>` (and recreate it) if you want it
fresh. Reset `crew_pgdata` and `rustfs_data` together: the database lists the stored files,
so a new database leaves the old files orphaned and new files leave the database pointing
at files that are gone.

**`down -v` still deletes every other volume of the project**, among them data you may
want to keep:

- `chat_pgdata`: the chat service's database.
- `plugins_pgdata`: the plugin databases (`plugins_db`).
- `es_plugins_data`: the plugin backends' own files, code, environments and logs, and the
  backups taken before plugin upgrades.
- `plugin_spa`: the approved plugins' web files.
- `auditor_data`: audit trail export files.
- `plugin_egress_policy`: the plugin egress proxy's policy, which the plugin node writes again.
- `redis_data` and the temporary volumes.

Use plain `docker compose down` to stop the stack and keep all of them.

#### Upgrade step: move stored files to the external `rustfs_data`

You need this step once when `docker volume ls --filter name=rustfs_data` lists
`<project>_rustfs_data` but not `<INSTANCE_PREFIX>rustfs_data` (releases up to v1.7.x and
`developer` checkouts from before this change). There `rustfs_data` was a volume of the
Compose project, so Docker named it `<project>_rustfs_data`: `src_rustfs_data` for a stack
started from `src/`, or `<COMPOSE_PROJECT_NAME>_rustfs_data` if `src/.env` sets one. Now the
stack mounts the external volume `<INSTANCE_PREFIX>rustfs_data` (`rustfs_data` with no
prefix) instead. Copy the files over **before** the first start of the new version. If you
skip it, `docker compose up` stops because `rustfs_data` does not exist; if you only create
the volume, the stack starts on an empty one, and Storage and knowledge collections list
files that cannot be opened.

Stop the old stack with plain `docker compose down` (never `-v`: on the old version that
deletes the old volume), update, then copy. `docker volume ls --filter name=rustfs_data`
lists every volume with that name in it; the old one is `<project>_rustfs_data`, where the
project is the folder you started EpicStaff from (`src`) or your `COMPOSE_PROJECT_NAME`. The
commands below use `src_rustfs_data` and an empty `INSTANCE_PREFIX`, so replace either name
if yours differs:

```bash
docker volume create rustfs_data
docker run --rm -v src_rustfs_data:/from:ro -v rustfs_data:/to python:3.12.10-slim@sha256:fd95fa221297a88e1cf49c55ec1828edd7c5a428187e67b5d1805692d11588db cp -a /from/. /to/
cd src
docker compose up -d
```

The same commands work in PowerShell. `cp -a` keeps the owner, permissions and timestamps
of every file. If the copy prints an error, the old stack was probably still running: stop
it, run `docker volume rm rustfs_data` and `docker volume create rustfs_data`, and copy
again.

Copy only into an empty volume. Copying into a volume the new version has already used
merges the two without a message, and where the same file exists in both, the old copy
replaces the newer one. If the new version already started without the copy and nothing was
uploaded since, stop it with `docker compose down`, run `docker volume rm rustfs_data`, then
the steps above. If files were uploaded since, download them from Storage first and upload
them again after the copy.

The old volume stays as it was; once Storage files and knowledge documents open again,
remove it with `docker volume rm src_rustfs_data`.

### `src/.env`

`src/.env` is gitignored, so a fresh clone has none. `src/env.yaml` is the single
source of truth for every variable, and `scripts/envtool.py` renders it into
`src/.env`:

```bash
python scripts/envtool.py --dev   # development defaults (the dev column of src/env.yaml)
python scripts/envtool.py         # production defaults
```

Both overwrite `src/.env`. To answer a few questions instead, add `--setup`:

```bash
python scripts/envtool.py --setup --dev   # local: asks which features to turn on
python scripts/envtool.py --setup         # production: asks URL, HTTPS, features, release tag; generates every secret
```

In production, `--setup` picks the server size (Django servers and chat workers) from the CPUs of
the machine it runs on, hyperthreads counted: 1-3 small, 4-7 medium, 8 or more large. Run it on the
server itself, or pick the size under advanced settings.

With an existing `src/.env`, `--setup` offers to change features (it rewrites only
`CHAT_ENABLED`, `SESSION_AUDIT_TRAIL_ENABLED`, `USER_AUDIT_TRAIL_ENABLED`, `PLUGINS_ENABLED` and `COMPOSE_PROFILES`; turning
plugins on also fills unset plugin secrets, asks for the plugin addresses (`PLUGINS_HOST_TEMPLATE`,
pre-filled with `{id}-app.<parent of EpicStaff's host>`) unless it is valid, and locally moves EpicStaff to `http://epicstaff.localhost`, the host plugins need), tune performance and limits
(server size, the longest a code node may run, the log level of every service), add missing settings, or start
over while keeping the existing credentials. It needs a terminal: in Docker, run it with
`docker run -it`. After pulling new variables, `make env-update` (or
`python scripts/envtool.py --update`, `DEV=1` / `--dev` for development defaults) appends
only the variables your `src/.env` lacks and never changes existing lines, with one exception: an old
`PLUGINS_BASE_DOMAIN=<domain>` becomes `PLUGINS_HOST_TEMPLATE={id}.<domain>`, so plugin addresses stay
the same.

Without Python, copy the tracked template instead: `cp src/.env.example src/.env`.
`src/.env.example` is the **production** template: every variable without a default is
commented out as `# NAME=<enter your value>` — the database, Redis and storage users and
passwords, `DJANGO_SECRET_KEY` and the other secrets, `DJANGO_FRONTEND_BASE_URL`,
`DJANGO_CORS_ALLOWED_ORIGINS` and a few more. Uncomment each one and set a value (long random
strings for the secrets — `envtool.py --setup` generates them for you); compose refuses to
start while one of them is missing. Also either set `NGINX_SSL_MODE=off` or provide
certificates (see [setup/ssl.md](setup/ssl.md)).

For a public deployment, also set the host-facing values in `src/.env` by hand —
`NGINX_SERVER_NAME` (the public domain), `DJANGO_FRONTEND_BASE_URL`, `WEBHOOK_PUBLIC_BASE_URL`
(the address outside services call webhooks on, normally the same one), `DJANGO_ALLOWED_HOSTS`
(default `*`), `NGINX_SSL_MODE` together with `DJANGO_REFRESH_COOKIE_SECURE=true` for HTTPS
(see [setup/ssl.md](setup/ssl.md)), `DJANGO_CORS_ALLOWED_ORIGINS` only when the frontend and
API are on different origins (see [setup/cors.md](setup/cors.md)), and the SMTP values
`DJANGO_EMAIL_HOST` / `DJANGO_EMAIL_PORT` / `DJANGO_EMAIL_USER` / `DJANGO_EMAIL_PASSWORD`
(see [rbac/password_recovery.md](rbac/password_recovery.md)). Left blank, email falls back to
the console backend and self-service password reset is disabled. The development defaults
(`--dev`) set `DJANGO_EMAIL_HOST=mailpit`, a mail catcher with a web UI on port 8025 — never
deploy publicly with it, or password-reset tokens go there instead of to users. Every webhook
trigger is reached on `WEBHOOK_PUBLIC_BASE_URL`; of EpicStaff's routes, only `/webhooks/` and
`/voice/` need to be reachable from outside.

---

## User Management

### Reset user (console)

Deletes **all** existing users and API keys, then creates a fresh superuser and a new
`realtime-default` API key. Use this when you are locked out or need to start fresh
without wiping the entire database.

#### Inside Docker

```bash
docker exec -it django_app python manage.py reset_user --username admin --password secret
docker exec -it django_app python manage.py reset_user --username admin --password secret --email admin@example.com
```

#### Locally (outside Docker)

```bash
make django-manage CMD="reset_user --username admin --password secret"
```

The command prints the new API key to stdout — copy it immediately.

> **Warning:** This irreversibly deletes all users and API keys. All active JWT
> tokens and API keys will stop working.

### Reset user (REST API)

`POST /api/auth/reset-user/` — same effect, but requires a valid JWT or API key in
the `Authorization` header.

```bash
curl -X POST http://localhost:8000/api/auth/reset-user/ \
  -H "Authorization: Bearer <token>" \
  -H "Content-Type: application/json" \
  -d '{"username": "admin", "password": "secret"}'
```
