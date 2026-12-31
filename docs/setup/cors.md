# CORS setup (Django, realtime, webhook)

## What you need to do

Before you expose EpicStaff on a real domain, set `DJANGO_CORS_ALLOWED_ORIGINS` in
your `.env` to the origin(s) your users' browsers will
actually load the frontend from:

```
DJANGO_CORS_ALLOWED_ORIGINS=https://app.example.com
```

More than one trusted origin (comma-separated, no spaces):

```
DJANGO_CORS_ALLOWED_ORIGINS=https://app.example.com,https://admin.example.com
```

`python scripts/envtool.py --dev` fills it with the local-dev value
(`http://localhost:4200,https://localhost:4200`). **Never use a `--dev` file on
a real domain:** its signing keys and passwords are public (see
[signing-keys.md](../signing-keys.md)). If the origin is wrong,
django_app/realtime/webhook won't crash (the value is present, just wrong) — a
frontend on another origin than the API will silently get CORS-rejected instead. `src/.env.example` has no
value for it, only a commented-out line to fill in. If you leave it out of
`.env` entirely, `docker compose up` refuses to start *anything* — see
[If it won't start](#if-it-wont-start) below. The wizard
(`python scripts/envtool.py --setup`) sets it to the public URL you enter.

**Never set `DJANGO_CORS_ALLOWED_ORIGINS=*`.** For webhook/realtime (Starlette
`CORSMiddleware`) that's read as "trust every origin", and combined with
credentialed requests it reopens the exact vulnerability described below.

### Related: also set `DJANGO_FRONTEND_BASE_URL`

While you're editing `.env` for `DJANGO_CORS_ALLOWED_ORIGINS`, also make sure
`DJANGO_FRONTEND_BASE_URL` is set. It's unrelated to CORS but declared right next
to it in `.env.example`/`env.yaml`, and it's required for password-reset
emails. `docker-compose` also requires it.

## If it won't start

| You see | Cause | Fix |
| --- | --- | --- |
| `docker compose up` (or `config`) fails immediately, before any container starts, with `required variable DJANGO_CORS_ALLOWED_ORIGINS is missing a value` | `.env` is missing `DJANGO_CORS_ALLOWED_ORIGINS` (blank or absent). All three services declare it as required in `src/docker-compose.yaml` (`${DJANGO_CORS_ALLOWED_ORIGINS:?}`), so compose won't bring up *any* service — not just the ones that need it — until it's set. Most likely an existing deployment upgrading past this change, whose `.env` predates the variable. | Add `DJANGO_CORS_ALLOWED_ORIGINS` to `.env` with your trusted origin(s), then rerun. |
| Same, but for `DJANGO_FRONTEND_BASE_URL` | `.env` is missing `DJANGO_FRONTEND_BASE_URL`. `django_app` and `epicstaff-nginx` require it, same `${VAR:?}` mechanism. | Add `DJANGO_FRONTEND_BASE_URL` to `.env`, then rerun. |
| No crash anywhere, but the frontend gets CORS-rejected in the browser console | Either `DJANGO_CORS_ALLOWED_ORIGINS` is set but doesn't include the origin the browser is actually loading the frontend from, or realtime/webhook are running **outside docker-compose** (bare `uvicorn`, etc.) with a blank value — the `:?` requirement is enforced by docker-compose, not by Python, so nothing catches a blank value at that point; you just silently get no allowed origin. | Check the exact origin (scheme + host + port) in your browser's address bar / devtools and add it to the list; if running outside compose, set `DJANGO_CORS_ALLOWED_ORIGINS` yourself before starting the process. |

## Why this exists

Django (`django-cors-headers`) and Starlette's `CORSMiddleware` (realtime,
webhook) don't send a literal `*` when `allow_credentials`/
`CORS_ALLOW_CREDENTIALS` is enabled — they **reflect the request's `Origin`
header back**. Combined with a wildcard origin config, that let any website a
logged-in user visited make authenticated cross-origin requests using that
user's session and read the response. Security review finding #44 flagged
this on all three services; all three are now fixed by trusting only an
explicit allow-list instead.

---

## For maintainers

### How it's read

`DJANGO_CORS_ALLOWED_ORIGINS` is a single comma-separated env var, read
independently by all three services. In Python each service only requires the
variable to exist. A blank value is refused by `src/docker-compose.yaml`,
via the compose required-variable syntax `${VAR:?}`:
if the variable is unset or blank when compose interpolates the file, it
fails before any container is created, for the whole
stack, not just the service that declared it. `DJANGO_FRONTEND_BASE_URL` gets the
same treatment in the blocks of `django_app` and `epicstaff-nginx`.

The auditor (`auditor` profile) gets the same value, under the name
`CORS_ALLOWED_ORIGINS`, and allows credentials
(`src/auditor/app/main.py`).

| Service | Python-level check | Enforced by | `allow_credentials` | Consumed in |
| --- | --- | --- | --- | --- |
| Django (`django_app`) | Must exist | `docker-compose`: `${DJANGO_CORS_ALLOWED_ORIGINS:?}` | `True` | `src/django_app/django_app/settings/cors.py` |
| realtime | Must exist | `docker-compose`: `${DJANGO_CORS_ALLOWED_ORIGINS:?}` | `True` | `src/realtime/core/config.py`, consumed in `src/realtime/api/main.py` |
| webhook | Must exist | `docker-compose`: `${DJANGO_CORS_ALLOWED_ORIGINS:?}` | `False` | `src/webhook/app/core/settings.py`, consumed in `src/webhook/app/main.py` |

`realtime` and `webhook` also wait for `django_app` to report healthy before
starting (`depends_on: django_app: condition: service_healthy` in
`src/docker-compose.yaml`) — but that's regular startup ordering, not what
protects `DJANGO_CORS_ALLOWED_ORIGINS`: the `:?` check already blocks the whole
stack earlier if the variable is missing, before ordering even comes into
play. Webhook is the one service with `allow_credentials=False` — it has no
cookie-based auth (no session), so there's nothing credentialed CORS would
protect there.

### Running a service outside docker-compose

If you ever start `django_app`, `realtime`, or `webhook` directly — bare
`manage.py`, bare `uvicorn`, a debugger, a one-off script — the `${VAR:?}`
check does not apply; it's evaluated by docker-compose, not by
Python. django_app and realtime then take the variable from
the shell or from `src/.env`; webhook does not read `src/.env`, so set it in
the shell. When the variable is missing, the service stops at startup with `Not found environment: DJANGO_CORS_ALLOWED_ORIGINS.`
A blank value passes that check: realtime and webhook start with no allowed
origin, and every cross-origin request gets silently rejected with no error
printed anywhere.

**Recommendation:** set `DJANGO_CORS_ALLOWED_ORIGINS` (and `DJANGO_FRONTEND_BASE_URL`
for `django_app`) where that service reads it before starting the process, and
confirm with a real cross-origin request that CORS actually works — don't
rely on the process simply starting as proof it's configured.

`src/env.yaml` defines the only default
(`http://localhost:4200,https://localhost:4200`), used purely to
generate `src/.env` for local development (`envtool.py --dev`). A real
deployment's hand-created `.env` gets no default — set the variable
explicitly, or `docker compose up` refuses to start.

`DJANGO_CORS_ALLOWED_ORIGINS` and `DJANGO_FRONTEND_BASE_URL` are passed through explicitly
in the relevant services' `environment:` blocks in `src/docker-compose.yaml`.

### Do not reintroduce the wildcard

If a future change needs to widen CORS, do not go back to
`CORS_ALLOW_ALL_ORIGINS = True` / `allow_origins=["*"]` in code — that's
exactly the reflected-origin behavior this fix closes. Add the new trusted
origin to `DJANGO_CORS_ALLOWED_ORIGINS` instead.
