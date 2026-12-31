# Secrets in Sandboxed Python

How a credential reaches user code inside the sandbox (`sandbox_new`, the manager, and
`sandbox_worker`, which runs the code), and how it is kept out of
that code's output on the way back. Covers `get_secret()`, environment-based delivery, the
runtime allow-list, and the output scrubber. `SANDBOX_MASK_SECRET` decides only whether user
secrets are masked; the per-execution storage credentials are masked whatever it says.

For storage, encryption and the resolver see
[DEV_secrets_backend_guide.md](DEV_secrets_backend_guide.md).

---

## 1. The trip to the sandbox and back

One hop per row. Nothing polls for the wrong thing; each service listens only on the channel
that is its job.

| Hop | Direction | Carries |
|---|---|---|
| Redis `sessions:schema` | django_app → crew | the whole resolved graph, once per session |
| HTTP `POST /executions` | crew, agent or realtime (or django_app, for a Test-mode run) → `sandbox_new` | one execution request, its secrets sealed with the transport key |
| HTTP job pull on the manager's internal endpoints | `sandbox_new` → `sandbox_worker` | the job, its secrets already opened |
| Redis `code_results` | `sandbox_new` → whoever asked | stdout / stderr / result, already scrubbed |
| Redis `code_results:crew` | `sandbox_new` → crew (requests sent with `reply_to_crew_channel`) | the same result, read only by crew |

**Step 1 — the allow-list gate, before anything is published.**
`session_manager_service.run_session` calls
`secret_declaration_validator.violations(graph_id=...)` and raises `UndeclaredSecretError`
inside its `try` block if any node reads a secret it did not declare. The session is marked
`ERROR` and **nothing is published** — no partial run, no secret delivered.

**Step 2 — django_app resolves and publishes.** `redis_service.publish_session_data`
deep-copies and fills each secret into the copy sealed with the transport key
(`SecretResolver.resolve_payload`), and publishes that. The caller's original stays
unresolved and keeps only carrier ids, which are `Field(exclude=True)` and so never
serialize.

**Step 3 — crew is a courier for code secrets.** `crew` has no `SECRETS_ENCRYPTION_KEY`. The
`PythonCodeData` it builds a `PythonNode` from already contains `{name: sealed value}`
because it arrived that way. `run_python_code_service.run_code` forwards it verbatim in the
`ExecutionRequest` it submits:

```python
execution_request = ExecutionRequest(
    ...,
    secrets=python_code_data.secrets,
    reply_to_crew_channel=True,
)
```

It sets `reply_to_crew_channel`, registers the `execution_id` with its one process-wide
subscription to `code_results:crew` *before* submitting, then waits for that result.

**Step 4 — the sandbox opens the secrets.** The manager (`JobOrchestrator._open_secrets`,
`src/sandbox_new/manager/application/orchestrators.py`) decrypts every value with the
transport key. One that does not open refuses the submission with 400 naming the secret,
and nothing runs; the log names the secret, never its value. The worker pulls the job with
`SANDBOX_INTERNAL_TOKEN`, so the opened values never leave the compose network.

---

## 2. The subprocess boundary

This is the core of the design. The worker's pipeline steps
(`src/sandbox_new/worker/infrastructure/execution/steps/`) feed the child process through
**two channels that never cross**:

```
        ┌─────────────────────────────────────┐
        │ WrapCodeStep: wrap_code() → code.py │  ON DISK
        │ user code + preamble, NO secrets    │
        └─────────────────────────────────────┘
                          +
        ┌─────────────────────────────────────┐
        │ PrepareWorkspaceStep → env=         │  MEMORY ONLY
        │ EPICSTAFF_SECRETS={"NAME":"value"}  │
        └─────────────────────────────────────┘
                          ↓
        LaunchStep: create_subprocess_exec(launcher.py, ..., env=env)
```

Code goes to a file; secrets go to the environment. A credential therefore cannot end up in
a file by accident, which is the whole point.

**`PrepareWorkspaceStep`** starts from `build_base_env()`, which does **not** inherit the
worker's `os.environ` (so no worker credential reaches user code), and adds one variable:

```python
env["EPICSTAFF_SECRETS"] = json.dumps(job.secrets)
```

One JSON variable rather than one per secret: `Secret.name` is a free-form field and may
contain spaces, so per-name variables would need mangling. A job without secrets still gets
the variable, holding `{}`.

**`wrap_code()`** (`worker/infrastructure/execution/code_wrapper.py`) puts
`from epicstaff_secrets import get_secret` in the preamble, so node code calls
`get_secret("NAME")` with no import line, the same way it already uses `DotDict`. The import
sits **inside the `try` block** so a missing library reports through the same stderr path as
any other failure rather than killing the process before the worker can report it.

---

## 3. `get_secret()`

`src/shared/epicstaff_secrets/secrets.py` — a tiny library installed into every sandbox venv
(listed in `PREDEFINED_VENV_PACKAGES` in `src/sandbox_new/manager/settings.py`, so it is always
present).

```python
def get_secret(name: str) -> str:
    """Return the plaintext of a secret this node declared."""
    available = _load()
    if name not in available:
        declared = ", ".join(sorted(available)) or "none"
        raise SecretNotAvailableError(
            f"Secret '{name}' was not declared for this node. "
            f"Declared secrets: {declared}. "
            f"Add it to this node's secrets to make it readable."
        )
    return available[name]
```

Four deliberate choices:

- **No `default=` parameter.** A silently-`None` credential fails later and far more
  confusingly than an immediate exception.
- **`SecretNotAvailableError(RuntimeError)`, not `KeyError`.** The sandbox wrapper prints
  `str(e)` to stderr, and `KeyError.__str__` wraps its message in quotes.
- **The error lists what *was* declared**, so the fix is obvious from the message alone.
- **The payload is parsed once and cached** in a module dict. `clear_cache()` exists for
  tests; a real execution is a fresh process, so the cache never goes stale in production.

Because delivery is by name and the injected dict contains **only declared secrets**, an
undeclared name cannot be read even if the allow-list gate were somehow bypassed. Defence in
depth: the gate stops the session, and the injection stops the read.

---

## 4. Output masking

Even with everything above, one gap remained: nothing stopped code from leaking a secret it
was *legitimately given*. `print(get_secret("K"))` is the obvious case; an uncaught
exception whose message echoes a bad auth header is the one people actually hit.

That output reaches six consumers — `PythonCodeResult`, `GraphSessionMessage`, the SSE
stream, the tool observation handed to the LLM, and both containers' logs — all fed by three
things: `stdout`, `stderr`, and the return value. So the filter sits at the one point that
holds both the plaintext and the raw output, and all six get clean data with no change
anywhere else.

### 4.1 `ExecutionOrchestrator` and `src/shared/secret_scrubber.py`

The scrub runs once, in `ExecutionOrchestrator._build_result`
(`src/sandbox_new/worker/application/orchestrator.py`), not in a
pipeline step, so a step that fails after the child's output is captured cannot skip it.
The masked set is the union of two sources:

```python
# User secrets are masked only when MASK_SECRET is on; values the steps
# registered as always-masked (worker-issued credentials) are masked regardless.
user_secret_values = list((context.job.secrets or {}).values()) if self._mask_secrets else []
masked_values = [*user_secret_values, *context.always_masked]
```

- **User secrets** (`job.secrets`) join only when `MASK_SECRET` is on (§4.3).
- **Values registered through `ExecutionContext.mask_always()`** are always masked.
  `ConfigureStorageStep` registers the per-run `STORAGE_ACCESS_KEY` and `STORAGE_SECRET_KEY`
  in the same place it puts them into the child's env, so a step that hands the child a
  worker-issued value is the step that marks it for masking. The author never chose to see
  these, so the flag does not cover them.

Because the set is resolved once for the whole result, stdout, stderr and the result cannot
disagree about whether this run was masked.

`scrub()` takes `values`, not a name → value dict. The names play no part in masking, and
merging two dicts by name drops whichever value loses the key collision: a user secret named
`STORAGE_SECRET_KEY` would have overwritten the storage credential and left it unmasked.
`values` is a `Collection`, not an `Iterable`, because the orchestrator passes the same
argument to three `scrub()` calls and a generator would be empty from the second one on.

### 4.2 `secret_scrubber.py`

`sandbox_new` and the agent service share one scrubber, `src/shared/secret_scrubber.py` (the
agent masks the LLM and MCP credentials it opens out of its live tool events). It is tested in
`src/agent/tests/shared/test_secret_scrubber.py`, since the shared package has no test target of
its own.

| Behavior | Why |
|---|---|
| One fixed marker `MASK = "[REDACTED]"` | A per-secret mask would carry the secret's **name** into stdout, the SSE stream and the LLM's observation. None of them need it to understand something was withheld. |
| **No minimum length** — a 1-character secret is masked | Garbling nearby output is loud and self-correcting; leaking is silent and permanent. The `one-character-value` case of `test_scrub` pins the accepted cost. |
| Empty values are the one exclusion | `str.replace("")` matches between every character, so an empty literal would replace the entire output with masks. Not a length policy. |
| Both the raw value **and** its JSON-escaped form are matched | `result_data` is the return value under `json.dumps`, so a value containing a quote, backslash or non-ASCII character appears there only escaped. |
| Literals sorted **longest first** | If one value is a substring of another and the shorter is replaced first, the longer value's tail is left sitting beside the mask. |
| One compiled regex, one pass | The first version called `str.replace` per literal, which rescans and re-copies the whole text for every secret. Every literal goes through `re.escape` — a value like `sk-live.*x` must match as plain text. |
| `scrub()` is unconditional | The `SANDBOX_MASK_SECRET` check lives at the call site, so the flag is read in exactly one visible place: the `self._mask_secrets` check that decides whether user secrets join the masked set in `ExecutionOrchestrator._build_result` (§4.1). A caller that forgets it over-masks, which is the harmless direction. |

### 4.3 `SANDBOX_MASK_SECRET`

A required variable on the `sandbox_worker` service. Compose passes it through with no default, and `:?` aborts on an unset **or empty**
value, so an `.env` that lacks it or leaves it blank fails at `docker compose up`:

```yaml
# src/docker-compose.yaml
sandbox_worker:
  environment:
    SANDBOX_MASK_SECRET: ${SANDBOX_MASK_SECRET:?}
```

Declared in `src/env.yaml` (default `true` for production, `false` for development) and
generated into `src/.env` / `src/.env.example` — **edit `env.yaml` and run
`python scripts/envtool.py`** (`--dev` for development defaults), never the generated files.

`src/sandbox_new/worker/settings.py` reads it once at import time and hands it to
`ExecutionOrchestrator` as `mask_secrets`:

```python
MASK_SECRET = env.bool("SANDBOX_MASK_SECRET", True)
```

`Env.bool` (`foundation.utils.env`, the same rules as `src/shared/envtools.py`) is **strict**,
for this flag and every other one. The value is compared case-insensitively after stripping
whitespace, and anything outside the two accepted lists stops the sandbox at startup with a
`ValueError` naming the variable:

| Value | Masking |
|---|---|
| `false`, `0`, `no`, `off`, `n`, `f` | **off** |
| `true`, `1`, `yes`, `on`, `y`, `t` | on |
| anything else — a typo (`flase`, `ture`), `enabled`, `none` | the sandbox does not start: `ValueError` |
| empty — reachable only outside compose (a local run reading `src/.env`), since `:?` rejects an empty value | the sandbox does not start: `ValueError` |
| unset — reachable only outside compose | on (the in-code default) |

So a misspelled value can never switch masking off: `SANDBOX_MASK_SECRET=flase` fails startup
instead of reading as False. `none` is no exception — other `Env` readers turn it into `None`,
but `Env.bool` rejects it, because a `None` flag is falsy. Only an explicit false disables
masking.

`SANDBOX_BLOCK_NETWORK`, `SANDBOX_BLOCK_PRIVATE_NETWORK`, `SANDBOX_REQUIRE_ISOLATION` and
`SANDBOX_REQUIRE_SIGNAL_ISOLATION` are read the same way. An unset variable (possible only outside
compose) falls back to the confining value `true`. The value `src/env.yaml` generates for
`SANDBOX_BLOCK_NETWORK` is `false`: code can reach the internet unless you turn it on.

The worker does not log the masking state at startup, so a disabled scrubber shows only as
output that is no longer redacted.

> **Setting it false is a development affordance only.** Plaintext user secrets then reach
> execution results, the SSE stream, the LLM's tool observation, persisted
> `PythonCodeResult` rows and both containers' logs. The per-execution storage credentials
> stay masked either way.

### 4.4 What masking does not do

Scope is **accidental disclosure by an author who is already permitted to read the secret**.
A determined author can still exfiltrate by encoding the value, chunking it, or sending it
over the network. By default code can reach the internet and only private addresses are blocked
(`SANDBOX_BLOCK_PRIVATE_NETWORK`); `SANDBOX_BLOCK_NETWORK=true` cuts it off the internet.

This is documented in the module docstring too, so nobody mistakes the scrubber for a
boundary. It is a safety net.

---

## 5. Running the tests

The sandbox suite is not under `src/django_app` and needs its own invocation:

```bash
make sandbox_new-tests ARGS="-q"   # from the repo root
```

| File (under `src/sandbox_new/tests/` unless named in full) | Covers |
|---|---|
| `worker/infrastructure/test_prepare_workspace_step.py` | `EPICSTAFF_SECRETS` reaching the child as JSON, also for a job without secrets |
| `worker/infrastructure/test_code_wrapper.py` | the generated preamble the user code runs in |
| `worker/application/test_execution_orchestrator.py` | output masking of every result field, the `SANDBOX_MASK_SECRET` switch, always-masked storage credentials, a user secret named like a storage variable |
| `test_settings.py` | the four security flags parsed through the real settings module: explicit true and false values, a typo, empty or `none` value failing startup, and an unset value reading as true |
| `src/agent/tests/shared/test_secret_scrubber.py` (`make agent-tests`) | the shared scrubber: mask behavior, JSON-escaped forms, overlapping values, regex metacharacters |

The full value table of the shared `Env.bool` (`src/shared/envtools.py`) is in
`src/django_app/tests/settings_tests/test_env_bool.py`, next to the other `Env` tests.
foundation's copy in `foundation.utils.env` follows the same rules; it is pinned only through
`src/sandbox_new/tests/test_settings.py`, so change both together.

The switch is tested at the orchestrator level rather than through `scrub()`, because `scrub()`
does not consult the flag — testing it there would prove nothing.
