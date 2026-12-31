# Secrets Backend Developer Guide

Consolidated reference for how EpicStaff stores, resolves and protects credentials, and —
most importantly — **what you must do when you add a field, a node, or a service that
touches a secret**. Everything described here is actual runtime behavior.

Related focused docs: [secrets_endpoints.md](secrets_endpoints.md),
[sandbox_secrets.md](sandbox_secrets.md), [secret_usage.md](secret_usage.md).

Who may **change** which secret a resource references is a separate, RBAC-side concern —
`secrets:USE`, enforced by `SecretUseService` at each write point and documented in
[../rbac/DEV_rbac_backend_guide.md](../rbac/DEV_rbac_backend_guide.md) §5.6. The same
section covers the destination rule: a secret-bearing row may not be pointed at a new
endpoint (a config's `connection` endpoint fields, a `base_url`, an MCP `transport`) without
`USE`. It also covers the code rule: changing code that receives a secret needs `USE` too.
Everything in *this* guide is about storing, resolving and delivering the value once a
reference exists.

---

## 1. Mental model

A credential passes through four stages. Each is a separate defence, and each is the
*only* place its job is done:

```
┌────────────────────────────────────────────────────────────────────────┐
│ 1. AT REST        Fernet encryptedtext in Secret.value                 │
│    SecretEncryption is the only encrypt/decrypt implementation         │
│    Key derived from SECRETS_ENCRYPTION_KEY; only django_app holds it   │
├────────────────────────────────────────────────────────────────────────┤
│ 2. REFERENCED     Everything points at a Secret by FK or by name       │
│    No model, payload or API body carries plaintext                     │
├────────────────────────────────────────────────────────────────────────┤
│ 3. RESOLVED       SecretResolver turns a reference into plaintext as   │
│    LATE as possible — on a deep copy, never on the persisted object    │
├────────────────────────────────────────────────────────────────────────┤
│ 4. USED           Delivered to the consumer, then scrubbed on the way  │
│    back out (sandbox stdout/stderr/result → [REDACTED])                │
└────────────────────────────────────────────────────────────────────────┘
```

Four invariants shape everything. If a change breaks one of these, it is wrong even if the
tests pass:

- **django_app is the only service that can decrypt a stored secret.** `SECRETS_ENCRYPTION_KEY`
  and `SECRETS_ENCRYPTION_PREVIOUS_KEYS` reach only the containers that run the django_app image
  (`x-secrets-encryption-env` in `src/docker-compose.yaml`). The consuming services hold
  `SECRETS_TRANSPORT_KEY` instead, which opens the values django_app seals for them and never a
  database row.
- **Resolution happens on a copy.** `resolve_payload()` deep-copies before filling, and fills
  each slot with the value sealed with `SECRETS_TRANSPORT_KEY`, so no stored secret
  travels through Redis in plaintext. The run's temporary storage credentials do travel in that
  payload unsealed. The caller's object stays unresolved.
- **A Secret's identity is immutable; its value changes only in place.** The name never
  changes, except that a restore from the recycle bin renames the secret when a live one has taken
  its name. Rotating a credential is `SecretService.change_value`
  (`PUT /api/secrets/{id}/value/`), which keeps the id and the name, so no reference is
  repointed. `value` is `editable=False`: no serializer writes it except through the service.
  Several design decisions follow from this — see §7.
- **Secrets are org-scoped, and the name is the stable key.** A name is unique among an
  organization's live secrets; a secret in the recycle bin frees its name.
  Every resolution path filters by org; a name that exists only in another org is treated as
  missing, never borrowed.

---

## 2. Data model

| Model | Table | Purpose |
|---|---|---|
| `Secret` | `tables_secret` | `OrgScopedModel` + last edit + timestamps + metadata + soft delete. `name` (CharField 128), `value` (CharField 12000, `editable=False`, holds Fernet encryptedtext), `tail` (CharField 4, `editable=False`), `system` (storage credentials EpicStaff keeps for itself, never shown in the API), `is_placeholder` (created by an import and not given a real value yet). |

Constraints (`tables/models/secret_models.py`):

```python
soft_delete_consistency_constraint()
UniqueConstraint(
    fields=["org", "name"],
    condition=Q(active=True, system=False),
    name="unique_secret_name_per_org",
)
UniqueConstraint(
    fields=["org", "name"], condition=Q(system=True), name="unique_system_secret_name_per_org"
)
CheckConstraint(condition=~Q(value=""), name="secret_value_not_empty")
```

`tail` is the last 4 characters of the **plaintext**, stored so the UI can show
`****...ab12` without decrypting. Values shorter than 9 characters get `tail=""` and are
fully masked — a 6-character secret would otherwise be two-thirds disclosed by its own tail.

### 2.1 Who references a Secret

Two reference styles, and the distinction matters throughout the codebase:

**FK sites** — the secret is *chosen* by reference. One nullable FK, `on_delete=SET_NULL`:

| Model | Field |
|---|---|
| `LLMConfig` | `api_key_secret` |
| `EmbeddingConfig` | `api_key_secret` |
| `DecisionConfig` | `api_key_secret` |
| `OpenAIRealtimeConfig` | `api_key_secret`, `transcription_api_key_secret` |
| `ElevenLabsRealtimeConfig` | `api_key_secret` |
| `GeminiRealtimeConfig` | `api_key_secret` |
| `McpTool` | `auth_secret` |
| `TelegramTriggerNode` | `telegram_bot_api_key_secret` |
| `TwilioChannel` | `auth_token_secret` |
| `WebhookTriggerAuth` | `secret` |

> This table is illustrative. `usage_sources()` ([secret_usage.md](secret_usage.md) §1) is the
> authoritative, test-pinned registry of every reference site — if the two disagree, that one
> is right.

**Declaration sites** — `PythonCode.secrets` is an M2M to `Secret`, and it **is the
allow-list**: it says which secrets that code may read at runtime. Five places own a
`PythonCode` (`tables/services/secrets/python_code_sites.py`, `PYTHON_CODE_SITES`):

| Model | Field | Node type |
|---|---|---|
| `PythonNode` | `python_code` | `python` |
| `WebhookTriggerNode` | `python_code` | `webhook-trigger` |
| `ClassificationDecisionTableNode` | `pre_python_code` | `classification-decision-table` |
| `ClassificationDecisionTableNode` | `post_python_code` | `classification-decision-table` |
| `PythonCodeTool` | `python_code` | — (org-owned, not a flow node) |

`GRAPH_PYTHON_CODE_SITES` is the first four — the ones reachable from a graph id.
`PythonCodeTool` is org-owned, so a per-graph walk cannot find it and it is gated separately
(§6.2).

> **`PYTHON_CODE_SITES` is shared deliberately.** The declaration validator (§6.2) and the
> usage sources ([secret_usage.md](secret_usage.md) §1) both read it, so the two features
> cannot drift on which sites exist. If you add a sixth site, add it there and both pick it
> up. A site in `GRAPH_PYTHON_CODE_SITES` is picked up by graph versioning too.

### 2.2 Detail-row FK sites: Twilio, webhook auth

Most FK sites own an `org` column (`OrgScopedModel`), and flow nodes reach one through their
mandatory `graph` FK (`graph__org_id`). Two are neither: they are **detail rows**, hanging
off a parent by `OneToOneField`, and reach the org through that parent:

| Model | Org path | Parent |
|---|---|---|
| `TwilioChannel` | `channel__org_id` | `RealtimeChannel` (`OneToOneField`, also its PK) |
| `WebhookTriggerAuth` | `trigger__org_id` | `WebhookTrigger` (`OneToOneField`) |

The parent link being non-nullable is what makes this safe: no row exists without a parent,
so none can slip past an org filter. The direction matters — scoping `RealtimeChannel`
*through* `TwilioChannel` would be unsafe, because it would hide every channel that has no
Twilio detail row.

`TwilioChannel.account_sid` is a plain column by design: it is an identifier, not a
credential. Every credential on these two models is a `Secret` FK.

---

## 3. Encryption layer

`tables/services/secrets/encryption.py` — `SecretEncryption`, exported as the singleton
`secret_encryption`. **The only place a secret's text is encrypted or decrypted.**

```python
FernetRotatedCryptographer(
    settings.SECRETS_ENCRYPTION_KEY,  # encrypts and decrypts
    settings.SECRETS_ENCRYPTION_PREVIOUS_KEYS,  # decrypt only
    hkdf_info=b"epicstaff.secrets.at-rest.v2",
    max_data_size=MAX_TEXT_BYTES,
)
```

`FernetRotatedCryptographer` (`foundation.cryptographer`) derives one Fernet key from each of
these keys with HKDF-SHA256.

- **HKDF, not the key directly.** Fernet needs exactly 32 url-safe-base64 bytes;
  `SECRETS_ENCRYPTION_KEY` is an arbitrary string of at least 12 characters
  (`django_app/settings/secrets.py`). `info` separates this key from every other key derived
  from the same string.
- `salt=None` is required, not an oversight: the derivation must be reproducible across
  processes and restarts, so there is nowhere to store a random salt.
- `MAX_TEXT_BYTES = 8192`, checked on encrypt → `SecretTooLargeError` (400). This sizes
  `Secret.value`'s `max_length=12000`, which must hold the *encryptedtext*, not the input.
- `encrypt()` returns a `SealedValue` with a `write_to(secret)` method that assigns
  `value` and `tail` together — so no call site can set one and forget the other.
- `decrypt()` maps `InvalidToken` → `SecretDecryptionError` (500). That is an
  infrastructure fault (wrong key, tampered row), never a user error.

**Replacing `SECRETS_ENCRYPTION_KEY`.** Put the new key in `SECRETS_ENCRYPTION_KEY` and add the
old one to `SECRETS_ENCRYPTION_PREVIOUS_KEYS` (comma-separated, `none` when there is none). New
values are encrypted with the new key, and values under a previous key still decrypt. No command
re-encrypts the stored values: each moves to the new key only when it is written again.

Remove a previous key only when no stored value uses it, because a value that no listed key reads
cannot be decrypted. The key protects more than Secrets: also session callback secrets, plugin
setting secrets, plugin database passwords, plugin signing keys, market read tokens and the
checkpoints of paused sessions. Keep a removed key archived as long as a backup made under it can
be restored. `SECRET_KEY` does not protect any of these.

---

## 4. Resolution layer

`tables/services/secrets/secret_resolver.py` — `SecretResolver`, singleton
`secret_resolver`. The only code that decrypts a user's `Secret`. The other callers of
`SecretEncryption.decrypt` read their own encrypted values: plugin setting secrets, plugin
database passwords, plugin signing keys, market read tokens, organization storage credentials
and session callback secrets.

The main entry points (`resolve_sealed`, `resolve_many`, `resolve_named_sealed` and
`resolve_header_markers` are variants of them):

| Method | Input | Returns |
|---|---|---|
| `resolve(secret_id=, org_id=, context="")` | one id (or `None`) | plaintext, or `None` |
| `resolve_named(names=, org_id=, context="")` | list of names | `{name: plaintext}` |
| `resolve_payload(payload=, org_id=)` | a pydantic model | a **deep copy**, filled with values sealed with the transport key |

`context` is a human label (`"LLMConfig.api_key"`) used only in error messages.
`_message()` never interpolates the value — errors carry the id and a reason, nothing more.

### 4.1 `resolve_payload` and the two carrier conventions

`resolve_payload` walks the pydantic tree (models, lists, dicts) and fills the secret slots
from their carriers with sealed values. Two conventions, both enforced structurally:

**`<field>_secret_id` → `<field>`.** A field ending in `_secret_id` is the carrier; the
same name without that suffix is the slot. A carrier with no matching slot raises
`SecretResolutionError` rather than silently doing nothing.

**`secret_names` → `secrets`.** The reserved pair for declaration sites: a list of names in,
a `{name: sealed value}` dict out. (No collision with the suffix rule —
`"secret_names".endswith("_secret_id")` is `False`.)

**`epicstaff_secret(<name>)` markers.** In a dict field whose name ends in one of
`_MARKER_FIELD_SUFFIXES` (`extra_headers`, `connection`), in each marker of a string value
the name is replaced by the sealed value of the live secret of that name in `org_id` only. A name the
organization has no live secret for raises `SecretResolutionError`, so another
organization's secret never resolves.

The carrier fields are declared `Field(exclude=True)` on the pydantic models, so
`model_dump()` omits them. That is what keeps secret ids out of the published Redis payload,
and resolving on a copy keeps the caller's original unresolved:

```python
# tables/services/redis_service.py, in publish_session_data
# The caller's session_data stays unresolved; the sealed values exist only on this copy.
resolved = secret_resolver.resolve_payload(payload=session_data, org_id=org_id)
```

`publish_realtime_agent_chat` (`realtime/services/realtime_service.py`) does the same. It logs
only `connection_key` and `org_id`, never the whole payload.

The regression guard for all of this is
`tests/services_tests/test_session_payload_no_plaintext.py`.

### 4.2 Errors

| Condition | Exception | HTTP |
|---|---|---|
| Non-null reference, row missing or wrong org | `SecretResolutionError` | 500 |
| Row present, value will not decrypt | `SecretResolutionError` | 500 |
| Value over 8192 bytes on create or value change | `SecretTooLargeError` | 400 |
| Code reads an undeclared secret | `UndeclaredSecretError` | 400 |
| Write starts to use a secret the actor can view and lacks Use on | `EntityPermissionDeniedError`, naming the secrets of the whole write once | 403 |
| Write names a secret the actor cannot view or that does not exist, or the actor may act on no secret | `SecretUseDeniedError`, rendered by `custom_exception_handler` (per node in graph bulk save) | 400 |

A **null** reference is not an error — it means no credential is configured, which is
legitimate for providers that need none.

`resolve_named` is the exception to fail-loud: a name with no matching row is **omitted**,
not raised. The name comes from a string literal in user code, so a typo must not stop the
whole flow from starting; the sandbox raises at the `get_secret()` call instead, where the
error can name what *was* injected. Still fail-closed — no credential is exposed either way.

---

## 5. Writing secrets

`tables/services/secrets/secret_service.py` has two methods:

```python
class SecretService:
    def create(self, *, text: str, system: bool = False, **fields) -> Secret: ...
    def change_value(self, *, secret: Secret, text: str, actor: SecretActor | None) -> Secret: ...
```

`create` validates the name, encrypts the text and saves the row. `change_value` replaces the
value in place, in one transaction: it checks that `actor` may change this secret (a plugin's
service account may change only a secret it created) and that every webhook trigger authenticated
by the secret accepts the new value, re-encrypts, clears `is_placeholder`, records the last edit
and, after commit, pushes the new value to the integrations that keep a copy (§7). Neither
method changes a secret's name; only a restore from the recycle bin can (see the mental model above).

`SecretSerializer` (`tables/serializers/model_serializers/secret_serializers.py`) takes
`value` as `write_only` and required, and calls `create`. `SecretValueSerializer` calls
`change_value` for `PUT /api/secrets/{id}/value/`. Reads return `tail`, never `value`.

---

## 6. The allow-list

`PythonCode.secrets` is not documentation — it is enforced, in two places, for two different
reasons.

### 6.1 Save-time validation (convenience)

`PythonCodeSerializer.validate` (`tables/serializers/model_serializers/python_serializers.py`)
parses the code and rejects a save whose code reads an undeclared name, with a message
listing what is selected and what is available in the org:

```
Code calls get_secret("STRIPE_KEY") but that secret is not selected for this node.
Selected: none. Available in this organization: STRIPE_KEY, SLACK_TOKEN.
Select them under Secrets, or remove the calls.
```

This is a good error at the right moment, but it is **bypassable** — import, copy services,
management commands and direct DB writes all reach `PythonCode` without it.

### 6.2 Session-start enforcement (the real boundary)

`tables/services/secrets/declaration_validator.py`. This is the gate that actually holds:

```python
# tables/services/session_manager_service.py, inside run_session's try block
violations = secret_declaration_validator.violations(graph_id=graph_id)
if violations:
    raise UndeclaredSecretError("Session aborted: " + " ".join(v.describe() for v in violations))
```

- Walks `GRAPH_PYTHON_CODE_SITES`, so every graph-owned code site is covered by
  construction.
- Reports **every** violation at once, so one run tells the user everything to fix.
- Raised *inside* the try block so the existing handler marks the session `ERROR`, records
  the reason, and **publishes nothing** — no partial run, no secret delivered.
- `PythonCodeTool` is org-owned and unreachable from a graph id, so it is gated in the
  converter instead via `assert_tool_secrets_declared(tool_name=, code=, declared=)`, which
  already receives exactly the tools the session will use.

### 6.3 Detection is AST-based

`parse_code.parse_secret_names(code=)` walks the AST and collects the string literal from
`get_secret("NAME")` calls, matching both `get_secret(...)` (`ast.Name`) and
`module.get_secret(...)` (`ast.Attribute`).

Consequences worth knowing:

- A `get_secret` in a comment or an unrelated string does **not** count.
- A non-literal argument (`get_secret(name_var)`) is **invisible** to the parser, so neither the
  save nor the session start can check it. It works at run time when the secret is selected
  under Secrets, because every selected secret is injected, whether the code names it or not.
  When it is not selected, the call raises `SecretNotAvailableError`.
- Unparseable code returns an empty set rather than raising, so a syntax error surfaces as
  a syntax error at execution, not as a confusing secrets error at save.

---

## 7. Consequences of a fixed identity

A secret's id and name never change (apart from the rename on restore above), and its value
changes only in place. That is load-bearing in places that are easy to miss:

- **Rotation keeps every reference.** `SecretService.change_value` re-encrypts the value on
  the same row, so FK, name and header-marker bindings all resolve the new value on their
  next run — `SecretResolver` reads the row every time. Deleting and recreating under the
  same name is still possible; anything that remembers a secret by **id** breaks then, and
  anything that remembers it by **name** survives. This is why graph version snapshots record
  declared secret *names* ([secret_usage.md](secret_usage.md) covers the versioning fix) and
  why `resolve_named` is name-keyed.
- **A value held outside a run must be pushed on change.** The webhook trigger registry is re-pushed by
  the secret's `post_save` handler; Telegram registrations and the Twilio realtime
  channel-config cache are refreshed by `tables/services/secrets/value_change_propagation.py`
  (`forget_telegram_registrations` inside the transaction, `push_changed_value` on commit).
  The Twilio cache subscribes with `register_value_change_listener` (`realtime/apps.py`). A new
  integration that caches a secret's plaintext outside a run must register a listener too, or
  it keeps the old value until restarted.
- **Quickstart reuses a secret only when it is given one.** The caller sends either
  `api_key_secret_id` (an existing secret) or `api_key` (a new secret with a free name is
  created for it), never both.
- **Deleting a secret is silent by design at the DB layer.** A delete moves it to the recycle
  bin: every link to it stays, so a restore brings them back, but a binned secret never
  resolves. The purge then clears the links: every FK is `on_delete=SET_NULL` and the M2M rows
  disappear. The delete itself is never refused. That is precisely why the deletion-safety endpoint exists
  ([secret_usage.md](secret_usage.md)) — the UI has to tell the user what they are about to
  break, because the database will not.

---

## 8. What you must do

### 8.1 Adding a new credential field to a model

1. Add a nullable FK to `Secret` with `on_delete=SET_NULL`. Never a `CharField`.
2. **Exclude it from every import/export serializer.** Secret PKs are meaningless in
   another org, and `tests/import_export_tests/test_secret_export_exclusion.py` asserts no
   serializer exposes one. Add the new field name to that test's `FORBIDDEN_FIELD_NAMES`.
   A reference that must survive an export travels by **name**, never by PK: the secrets
   Python code declares are exported as `python_code.secret_names` and bound again on import
   (see [secret_usage.md](secret_usage.md), "Import and export").
3. If the field must be writable via the API, use
   `KeptLinkPrimaryKeyRelatedField(queryset=Secret.objects.all())`
   (`tables/serializers/utils/soft_delete_fields.py`). It is org-scoped, and it lets an entity
   be saved unchanged while its secret is in the recycle bin;
   `tests/services_tests/test_kept_reference_coverage.py` fails on a field that does not. A plain
   `PrimaryKeyRelatedField` validates against the unfiltered table and is a cross-org hole.
   That field **requires `context={"request": request}`**; without it it denies every pk.
4. If the value must reach another service, add the pydantic carrier pair
   (`<field>_secret_id` with `Field(exclude=True)`, plus the `<field>` slot, sealed on publish) and
   let `resolve_payload` fill it. Do not decrypt at the call site.
5. **Gate the field with a secret Use check**, so changing the reference requires
   `secrets:USE`. The serializer does not check it: add or extend the entity's
   `check_<entity>_write` in `tables/services/secrets/secret_use_checks.py`, call it at every
   write point that saves the entity, and map the serializer in
   `tests/services_tests/test_secret_reference_coverage.py`, which fails until the field is
   mapped or explicitly exempted with a written reason. If the field also decides where the
   secret is sent (a URL), add a destination check. See
   [../rbac/DEV_rbac_backend_guide.md](../rbac/DEV_rbac_backend_guide.md) §5.6.
6. Register a usage source so deletion safety still tells the truth — see
   [secret_usage.md](secret_usage.md) §7 "Adding a source". Note that source needs an
   `rbac_resource_types` declaration too; it has no default.
7. If the model is a graph child that versioning wipes and recreates, teach
   `GraphVersioningManager.collect_secret_declarations` / `restore_secret_declarations`
   about it, or a version restore will silently drop the reference.

### 8.2 Adding a new place user code can run

1. Add a `PythonCodeSite` to `PYTHON_CODE_SITES`. The declaration validator and the usage
   sources both pick it up automatically.
2. Decide whether it is graph-owned (goes in `GRAPH_PYTHON_CODE_SITES`, gated at session
   start) or org-owned (needs its own `assert_tool_secrets_declared` call at the point the
   session assembles it).
3. Deliver values through the child process **environment**, never by interpolating them
   into generated source — see [sandbox_secrets.md](sandbox_secrets.md).
4. Scrub the output before anything downstream reads it.

### 8.3 Things that will bite you

- **Never log a resolved payload.** Log the unresolved one. `redis_service.py` shows the
  pattern.
- **Never put a resolved value in `global_kwargs`.** It is repr-interpolated into generated
  source that gets written to disk.
- **Never resolve in place.** `resolve_payload` copies for a reason.
- **Do not add a `default=` to `get_secret()`.** A silently-`None` credential fails later
  and more confusingly than an immediate exception.

---

## 9. Test map

All paths are relative to `src/django_app/` unless stated otherwise.

| Area | Tests |
|---|---|
| Encryption, tail, size limit | `tests/services_tests/test_secret_encryption.py` |
| Resolver: entry points, carriers | `tests/services_tests/test_secret_resolver.py`, `test_payload_secret_fields.py` |
| Telegram registration and the LiteLLM client send the resolved key | `tests/services_tests/test_secret_service_call_sites.py` |
| CRUD API, permissions | `tests/api_tests/test_secret_api.py` |
| Cross-org reference isolation | `tests/api_tests/test_secret_selection_cross_org.py` |
| No secret ids in the Redis payload, no plaintext on the caller's object | `tests/services_tests/test_session_payload_no_plaintext.py` |
| Import/export exclusion guard | `tests/import_export_tests/test_secret_export_exclusion.py` |
| Copy services preserve the FK | `tests/services_tests/test_copy_services_secret_fk.py` |
| Allow-list: session start and save time | `tests/services_tests/test_secret_declaration_validator.py`, `tests/api_tests/test_secret_declaration_api.py` |
| Allow-list for org-owned tools | `tests/services_tests/test_tool_secret_declaration.py` |
| What actually gets injected | `tests/services_tests/test_declared_secret_injection.py`, `test_run_python_code_secrets.py`, `test_converter_emits_secret_ids.py` |
| Quickstart reuse | `tests/api_tests/test_quickstart_secret_reuse.py` |
| Telegram FK field | `tests/api_tests/test_telegram_trigger_secret_field.py` |
| Usage sources and payload | `tests/services_tests/test_secret_usage_sources.py`, `test_secret_usage_service.py`, `test_secret_usage_source_coverage.py` |
| Usage endpoints, query cost | `tests/api_tests/test_secret_usage_api.py`, `test_graph_list_cdt_secrets_query_count.py` |
| Usage visibility per role (readable/hidden) | `tests/services_tests/test_secret_usage_permission_filtering.py`, `tests/api_tests/test_secret_usage_permission_visibility.py` |
| `secrets:USE` service: delta, marker and destination rules, fail-safe | `tests/services_tests/test_secret_use_service.py`, `test_secret_use_view_glue.py`, `test_secret_use_exception_handler.py` |
| `secrets:USE` coverage — every Secret field mapped to a write-point check | `tests/services_tests/test_secret_reference_coverage.py` |
| `secrets:USE` per endpoint family | `tests/api_tests/test_secret_use_fk_fields.py`, `test_secret_use_bulk_save.py`, `test_secret_use_webhook_trigger_auth.py`, `test_secret_use_permission_plumbing.py`, `test_config_extra_headers_secret_use.py`, `test_config_connection_secret_use.py`, `tests/import_export_tests/test_config_marker_import_secret_use.py` |
| `secrets:USE` destination (`connection` endpoints, `base_url`, MCP `transport`) | `tests/api_tests/test_secret_use_destination.py` |
| Version round trip | `tests/graph_versioning_tests/test_secret_declarations.py`, `tests/api_tests/test_graph_version_secret_declarations.py` |
| Sandbox delivery and scrubbing | `src/sandbox_new/tests/worker/infrastructure/test_prepare_workspace_step.py`, `src/sandbox_new/tests/worker/application/test_execution_orchestrator.py`, `src/agent/tests/shared/test_secret_scrubber.py` |

The sandbox and scrubber suites live under `src/sandbox_new` and `src/agent`, not
`src/django_app`, and need a different pytest invocation — see [sandbox_secrets.md](sandbox_secrets.md) §"Running the tests".
