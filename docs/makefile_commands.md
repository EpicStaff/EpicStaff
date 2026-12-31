# Makefile Commands Reference

All commands must be run from the **project root directory** (where `Makefile` lives).

The Makefile covers local backend development: uv lockfiles and venvs,
Django management commands, and per-service test suites. These targets run on the
host with the service's own venv interpreter (`src/<service>/.venv`) and the repo
root on `PYTHONPATH`, so they work regardless of which venv (if any) is active.
`make env-update` appends missing variables to `src/.env` (see [`src/.env`](#srcenv)), and
`make e2e` / `make e2e-ui` run the end-to-end tests (see [e2e-tests.md](e2e-tests.md)).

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

Requires a Postgres at `DB_HOST:DB_PORT` and a Redis at `REDIS_HOST:REDIS_PORT` that the host can
reach. The stack's `crewdb` and `redis` publish no port: publish both in
`src/docker-compose.override.yaml` (gitignored; Compose loads it only when you start the stack
without `-f`) and set the four variables in the shell.

Bind each port to loopback only. The development passwords are public, and a mapping without an
address opens the port to your whole network:

```yaml
services:
  crewdb:
    ports: ["127.0.0.1:5432:5432"]
  redis:
    ports: ["127.0.0.1:6379:6379"]
```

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
service under `src/` except `django_app` (which uses `django-tests`) and `shared`, so a new
service gets one automatically: `crew-tests`, `agent-tests`, `sandbox_new-tests`,
`knowledge_new-tests`, `realtime-tests`, `webhook-tests`, and so on. Same `ARGS`
convention as `make django-tests`.

`make shared-tests` runs every suite of `src/shared`, one after another. To run one suite or
pass `ARGS`, use `make shared-tests-<suite>`: `tools`, `models`, `audit`, `dotdict`,
`epicstaff_storage` or `communication`.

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
`opensearch_data`, `storage_data` and `mcp-network` as `external: true`, so Compose will
not create them. Create them once per machine (with your `INSTANCE_PREFIX` in front of each
volume name if you set one):

```bash
docker volume create sandbox_venvs
docker volume create crew_pgdata
docker volume create media_data
docker volume create opensearch_data
docker volume create storage_data
docker network create mcp-network
```

`docker compose down -v` does **not** delete the external volumes: the main database
(`crew_pgdata`), uploaded media (`media_data`), sandbox environments (`sandbox_venvs`),
the audit index (`opensearch_data`) and the storage service's files (`storage_data`:
Storage files, knowledge collection documents, avatars and uploaded plugin packages).
Remove one explicitly with `docker volume rm <name>` (and recreate it) if you want it
fresh. Reset `crew_pgdata` and `storage_data` together: the database lists the stored files,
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
- `prometheus_data` and `grafana_data`: the collected metrics, and Grafana's users and settings.
- `redis_data` and the temporary volumes.

Use plain `docker compose down` to stop the stack and keep all of them.

**Coming from a version that kept the stored files in the project volume** (releases up to
v1.7.x and earlier `developer` checkouts): if `docker volume ls` lists `<project>_rustfs_data`
(`src_rustfs_data` by default) but no `storage_data`, copy the files into the new volume before
the first start. The commands are in step 5 of
[Upgrading to a newer release](../.github/release-bundle/INSTALL.md#upgrading-to-a-newer-release).

### `src/.env`

`src/.env` is gitignored, so a fresh clone has none. `src/env.yaml` is the single
source of truth for every variable, and `scripts/envtool.py` (needs PyYAML:
`pip install pyyaml==6.0.3`) renders it into `src/.env`:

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
the machine it runs on, hyperthreads counted: 1-3 small, 4-7 medium, 8 or more large. It takes a
smaller size when the memory limits of that one do not fit the machine's memory, and fits the
limits to it. Run it on the server itself, or pick the size under advanced settings.

With an existing `src/.env`, `--setup` offers to change features (it rewrites only
`CHAT_ENABLED`, `SESSION_AUDIT_TRAIL_ENABLED`, `USER_AUDIT_TRAIL_ENABLED`, `PLUGINS_ENABLED`, `REALTIME_ENABLED` and `COMPOSE_PROFILES`, where `monitoring` alone turns monitoring on, and in production fits the memory limits again when the features change; turning
monitoring on also shows the Grafana user and password, keeps them on Enter or takes new ones
(`GRAFANA_ADMIN_USER`, `GRAFANA_ADMIN_PASSWORD`, see [setup/monitoring.md](setup/monitoring.md)); turning
plugins on also fills unset plugin secrets, asks for the plugin addresses (`PLUGINS_HOST_TEMPLATE`,
pre-filled with `{id}-app.<parent of EpicStaff's host>`) unless it is valid, and locally moves EpicStaff to `http://epicstaff.localhost`, the host plugins need), tune performance and limits
(server size, the longest a code node may run, the log level of every service, in production the memory limits), add missing settings, or start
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
(see [setup/ssl.md](setup/ssl.md)), `DJANGO_CORS_ALLOWED_ORIGINS` (the public address, plus any
other origin that calls the API; see [setup/cors.md](setup/cors.md)), and the SMTP values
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

Deletes **all** existing users and their personal API keys, then creates a fresh superadmin.
The SYSTEM API key stays, and no new key is created. Use it only to
start fresh without wiping the entire database. If you are only locked out, reset one account
instead; this asks for the new password and deletes no user:

```bash
docker exec -it django_app python manage.py reset_password <email>
```

#### Inside Docker

```bash
docker exec -it django_app python manage.py reset_user --email admin@example.com --password '<strong password>'
```

#### Locally (outside Docker)

```bash
make django-manage CMD='reset_user --email admin@example.com --password "<strong password>"'
```

Run it from bash (Git Bash on Windows) with the quotes exactly as shown: on Windows, single quotes
around the password would become part of it. Don't use a `$` in this password: make and the shell
would change it.

The password stays in your shell history and shows in the process list while the command runs. Use a
temporary one and change it after you log in.

> **Warning:** This irreversibly deletes all users and their personal API keys. All active JWT
> tokens and personal API keys will stop working.

### Reset user (REST API)

`POST /api/auth/reset-user/` — same effect, but requires the JWT of a superadmin in the
`Authorization` header. It refuses every API key, also the SYSTEM key.

```bash
curl -X POST http://localhost/api/auth/reset-user/ \
  -H "Authorization: Bearer <token>" \
  -H "Content-Type: application/json" \
  -d '{"email": "admin@example.com", "password": "<strong password>"}'
```
