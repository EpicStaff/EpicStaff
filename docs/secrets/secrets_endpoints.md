# Secrets Endpoints

The HTTP surface for managing credentials: `/api/secrets/` create / read / delete, the
in-place value change, and the deletion-safety usage endpoint. For how values are encrypted, resolved and delivered see
[DEV_secrets_backend_guide.md](DEV_secrets_backend_guide.md); for what the usage payload
means see [secret_usage.md](secret_usage.md).

---

## The viewset

`SecretViewSet` (`tables/views/model_view_sets.py`) is **create / read / delete**, plus a
dedicated action that changes a value in place:

```python
class SecretViewSet(
    EntityPermissionQuerysetMixin,
    OrgScopedViewSetMixin,
    RecycleBinActionsMixin,
    mixins.ListModelMixin,
    mixins.CreateModelMixin,
    mixins.RetrieveModelMixin,
    mixins.DestroyModelMixin,
    viewsets.GenericViewSet,
):
    permission_classes = [IsAuthenticated, DenyPersonalAndSystemApiKeys, HasOrgPermission]
    rbac_resource_type = ResourceType.SECRETS
    rbac_action_map = {
        **DEFAULT_ACTION_MAP,
        **RECYCLE_BIN_ACTION_MAP,
        "usage": Permission.READ,
        "value": Permission.UPDATE,
    }
```

Things to note:

- **No PUT, no PATCH on the secret itself.** The name is immutable. The value changes only
  through `PUT /api/secrets/{id}/value/`, which keeps the id and the name, so nothing that
  references the secret has to be repointed.
- **`DenyPersonalAndSystemApiKeys`.** A personal or system API key cannot enumerate, create
  or change secrets even if its owner's role would allow it — the same treatment
  key-management endpoints get. A plugin's service account passes when its declared access
  grants the permission.
- **`usage` and `value` are mapped explicitly.** `HasOrgPermission` default-denies any custom
  `@action` that is not in `rbac_action_map`, so the mapping is required, not decorative.

The bases filter the queryset to the secrets of the active org the caller can view, and `org` / `created_by` are stamped on create. The active org comes from the
`X-Organization-Id` header.

### Permissions

`ResourceType.SECRETS` bitmasks as seeded (see
[../rbac/roles_and_permissions.md](../rbac/roles_and_permissions.md)):

| Role | Bitmask | Effect |
|---|---|---|
| Org Admin | 79 (CRUD + use) | full management |
| Member | 0 (no grant) | cannot list, reference, create or delete secrets |
| Viewer | 0 (no grant) | same as Member |

So a Member cannot select a secret for a node. To allow it, give the user a custom role that has
the Member permissions they need plus `secrets` · `read` and `use` (a user has one role per
organization). Grant `use` only to people you trust with the values: whoever holds it and can edit
and run code can read any secret of the organization from that code, and output masking does not
prevent it ([sandbox_secrets.md](sandbox_secrets.md)).

---

## `GET /api/secrets/`

Every secret of the active org the caller can view, except the ones in the recycle bin and the
system secrets EpicStaff keeps for itself. Paged with `?limit=` (50 by default, 1000 at most) and
`?offset=`. Includes `usage_count` and `entity_actions_allowed` (the caller's permissions on that
secret) per row.

```json
{
  "count": 1,
  "next": null,
  "previous": null,
  "results": [
    {
      "id": 12,
      "name": "STRIPE_KEY",
      "tail": "ab12",
      "is_placeholder": false,
      "metadata": {},
      "org": 1,
      "created_by": { "id": 3, "display_name": "Jane Doe", "avatar_url": null },
      "created_at": "2026-08-01T10:00:00Z",
      "updated_at": "2026-08-01T10:00:00Z",
      "usage_count": { "readable": 2, "hidden": 1 },
      "entity_actions_allowed": ["read", "use"]
    }
  ]
}
```

`value` is **never** in a response — it is `write_only`. `tail` is the last 4 plaintext
characters, or `""` for values shorter than 9 characters. `is_placeholder` is read-only: true
for a secret an import created with a placeholder value, until its value is changed.

`usage_count` is an **object, not an integer**, and it is filtered by the caller's
permissions:

| Key | Meaning |
|---|---|
| `readable` | distinct resources referencing this secret that the caller is shown: every flow and tool (a hidden flow by its name only), and any other resource whose type the caller holds READ on |
| `hidden` | the other distinct resources referencing it |

`readable + hidden` is the total number of distinct resources referencing the secret, and is
the same for every caller in the org — only the split between the two moves. The field is a
pair because a secret is typically referenced from several resource kinds at once and a
caller may hold `flows:READ` without `llm_configs:READ`, so one number cannot say both how
much is inspectable and how much would break on delete.

Three states the UI has to tell apart:

| Response | Meaning |
|---|---|
| `{"readable": 0, "hidden": 0}` | not referenced anywhere |
| `{"readable": 2, "hidden": 1}` | referenced 3 times; 2 are inspectable |
| `{"readable": 0, "hidden": 1}` | referenced, but by nothing the caller can see — **not** the same as unused |

**Deletion warnings must use `readable + hidden`, never `readable` alone.** Deleting breaks
*every* referencing resource, including the ones the caller cannot see, so a
warning computed from `readable` would fall silent on exactly the case where it matters most.
What permission filtering hides is *which* resources, never *whether* there are any.

The whole list costs a fixed number of queries regardless of how many secrets the org has —
one prepared count map is computed per request, not per row. See
[secret_usage.md](secret_usage.md) for the counting rules, the readable/hidden split, and why
this is not simply a row count.

## `GET /api/secrets/{id}/`

One secret, same shape as a list row. Another org's secret, or one the caller cannot view, is a **404**, not a 403 — a 403
would confirm the row exists.

Unlike the list, this computes the count for that one secret only, in a few queries,
instead of building the whole org's map to read one key out of it. It reports the same
numbers the list reports for that secret.

## `POST /api/secrets/`

```json
{ "name": "STRIPE_KEY", "value": "<the key>", "metadata": {} }
```

`value` is required and write-only. The response is the created row (with
`usage_count: {"readable": 0, "hidden": 0}`), and the plaintext is not echoed back.

| Failure | Status | Detail |
|---|---|---|
| Name already used in this org | 400 | `A secret with this name already exists in this organization.` |
| `value` over 8192 bytes | 400 | `secret_too_large` |
| `value` missing or blank | 400 | standard DRF field error |
| Role lacks CREATE on `secrets` | 403 | |
| Authenticated with a USER or SYSTEM API key | 403 | `DenyPersonalAndSystemApiKeys` |

Uniqueness is enforced by `OrgScopedUniqueTogetherValidator` on `["name"]`, which scopes
the check to the active org — a plain `UniqueTogetherValidator` would leak the existence of
another org's identically-named secret.

`usage_count` is read-only: sending it is ignored, not stored or echoed.

## `DELETE /api/secrets/{id}/`

Moves the secret to the recycle bin. It leaves the list and its name is free again. Its
encrypted value and every link to it stay until the purge, so
`POST /api/secrets/{id}/restore/` (needs CREATE on `secrets`) brings them back working. If another secret
took the name meanwhile, the restored one is renamed (`<name>-2`): links by id work again, but an
`epicstaff_secret(<name>)` marker with the old name reaches the other secret, and code that calls
`get_secret("<name>")` is refused when the session starts, until you change the name in the code or
select the other secret. The purge
deletes the value and clears the links for good: every referencing FK is `on_delete=SET_NULL` and
the `PythonCode.secrets` M2M rows disappear. See
[SOFT_DELETE_FEATURE.md](../soft_delete/SOFT_DELETE_FEATURE.md).

**It always succeeds, and it does not check usage.** A binned secret never resolves, so what
uses it breaks: a run with an LLM config that holds it fails with `SecretResolutionError`, and a
flow whose code calls `get_secret("NAME")` is refused when the session starts.

That is exactly why the usage endpoint exists: the UI is expected to call it first and warn.
The backend deliberately does not block the delete, because "this secret is in use" is a
judgement for the user, not an error.

Computes no usage at all, so it costs nothing beyond the lookup.

## `PUT /api/secrets/{id}/value/`

Replaces the value in place. The id and name stay, so everything bound to the secret — by
FK, by name (`get_secret("NAME")`) or by an `epicstaff_secret(NAME)` header marker — uses the
new value from its next run, with no node or config edited. A run already in progress keeps
the value it resolved at its start.

```json
{ "value": "<the new key>" }
```

The response is the secret, same shape as retrieve; the value is not echoed back.

**Permission: Edit on the secret (`secrets:UPDATE`), and Run on every flow whose live trigger
nodes authenticate with it** (webhook key, Telegram `secret_token`, bot key; a binned webhook
trigger included). `secrets:USE` is not required, but the role editor recommends it alongside: an Edit holder changes the value for every
integration bound to the secret. A plugin's service account may change only a secret it
created.

After the commit the change reaches the places that hold the value outside a run:

| Holder | What happens |
|---|---|
| Webhook trigger registry | re-pushed by the secret's `post_save` handler |
| Telegram triggers (auth secret or bot key) | re-registered with Telegram; the registration record is cleared in the same transaction, so a failed push is retried by the next ordinary registration |
| Twilio realtime channels | channel-config cache invalidated |

Replacing a Telegram bot key with a **different** bot's token leaves the previous bot's
webhook pointing at EpicStaff; remove it in Telegram if that bot is retired.

The change is recorded as one `UPDATED` user action and as the secret's last edit; neither
carries the value or its tail.

| Failure | Status | Detail |
|---|---|---|
| `value` missing or blank | 400 | field error under `value` |
| `value` over 8192 bytes | 400 | `secret_too_large` |
| A webhook trigger authenticated by this secret cannot accept the value (e.g. under 32 characters, or not a Telegram-safe token) | 400 | field error under `value` |
| A plugin's service account changing a secret it did not create | 400 | field error under `value` |
| Caller lacks Edit on the secret | 403 | |
| Caller lacks Run on such a flow | 403 | `trigger_nodes_require_use_permission` |
| Another org's, a hidden, a binned or a system secret | 404 | |

## `GET /api/secrets/{id}/usage/`

The resources in the active org that reference this secret, for the deletion-safety dialog. It
needs View on the secret. A flow or a tool that uses the secret is always named; a flow the caller
cannot view has `id: null` and no nodes. Any other resource is listed only with READ on its type,
and counted in `hidden_total` otherwise.

```json
{
  "readable_total": 3,
  "hidden_total": 1,
  "categories": [
    {
      "key": "flows",
      "items": [
        {
          "id": 12,
          "name": "Payments flow",
          "nodes": [
            { "id": 48, "node_number": 3, "name": "charge_card", "node_type": "python", "code_field": "python_code" }
          ]
        }
      ]
    },
    { "key": "tools", "items": [{ "id": 7, "name": "Stripe refund", "type": "mcp_tool" }] },
    { "key": "llm_configs", "items": [{ "id": 3, "name": "gpt-4o prod", "type": "llm_config" }] }
  ]
}
```

An item outside `flows` carries `type` (which model it is) and `id`: the resource's own id,
except `webhook_trigger_auth`, which reports its webhook trigger's id, and `twilio_channel`,
which reports its realtime channel's id. An item is one `(type, id)`, so two same-named
resources (voice configs and Twilio channels have no unique name) are two items, and two
usages in both totals.

`readable_total` is the number of items actually listed across `categories`; `hidden_total`
counts the referencing resources withheld from it. There is no `total` key — the two
aggregates are the complete set, and a client wanting the unfiltered figure adds them.

An unused secret returns `{"readable_total": 0, "hidden_total": 0, "categories": []}` — a
category is present only when it has items, so the frontend never renders an empty group.

**A category the caller cannot read is omitted exactly like an empty one**, never returned
with an empty `items` array. That is deliberate: this endpoint returns resource *names*, so a
present-but-empty category would disclose which *kind* of resource is hiding the secret. The
consequence is that `{"readable_total": 0, "hidden_total": 2, "categories": []}` and
`{"readable_total": 0, "hidden_total": 0, "categories": []}` differ only in `hidden_total` —
the UI must read that field to tell "used, invisible to you" from "unused."

Field meanings, the `readable_total`-vs-node-count distinction, the `code_field` values, and
how visibility is resolved per source are documented in
[secret_usage.md](secret_usage.md). The response schema and all three examples are also in
Swagger (`tables/swagger_schemas/secret_schemas.py`).

404 for another org's or a hidden secret, same as retrieve.

## `POST /api/internal/secrets/sealed-value/`

System API key only. The chat service reads a secret for one of its users through it:

```json
{ "token": "<the user's access JWT>", "org_id": 1, "secret_id": 12 }
```

The answer is `{"value": "<ciphertext>"}`, sealed with `SECRETS_TRANSPORT_KEY`; the plaintext
is never in an answer, an error or a log line. Checked in this order:

| Failure | Status |
|---|---|
| Malformed body | 400 |
| Token invalid, expired or revoked, or its user inactive | 401 |
| The user may not act in the org, or the org is inactive or unknown | 404 |
| The user holds `secrets:USE` on no secret in the org | 403 |
| Secret missing, in another org, in the recycle bin, a system secret, or one the user cannot view | 404 |
| The user can view the secret but lacks Use on it | 403 |
| The stored value cannot be decrypted | 500 |

---

## Referencing a secret from another endpoint

Secrets are selected by **id**, never by sending a plaintext key. Two shapes:

**Single FK** — the write field is the model field name **plus `_id`**:

| Endpoint | Write field |
| --- | --- |
| `/api/llm-configs/` | `api_key_secret_id` |
| `/api/embedding-configs/` | `api_key_secret_id` |
| `/api/decision-configs/` | `api_key_secret_id` |
| `/api/openai-realtime-configs/` | `api_key_secret_id`, `transcription_api_key_secret_id` |
| `/api/elevenlabs-realtime-configs/`, `/api/gemini-realtime-configs/` | `api_key_secret_id` |
| `/api/mcp-tools/` | `auth_secret_id` |
| `/api/twilio-channels/` | `auth_token_secret_id` |
| `/api/webhook-triggers/` | `auth_secret_id` (write-only) |
| telegram trigger nodes | `telegram_bot_api_key_secret_id` |

`/api/openai-realtime-configs/` is the only one carrying two — a realtime session can use a
different credential for transcription than for the model itself.

```json
POST /api/llm-configs/
{ "custom_name": "gpt-4o prod", "model": 4, "api_key_secret_id": 12 }
```
**Declaration list** — anything owning a `PythonCode` takes `secret_ids`, the allow-list of
secrets that code may read:

```json
{ "code": "def main(**kwargs):\n    return get_secret(\"STRIPE_KEY\")\n",
  "entrypoint": "main", "secret_ids": [12] }
```

Both use org-scoped related fields, so **another org's secret id is rejected exactly like a
nonexistent one** — `Invalid pk "N" - object does not exist`, revealing nothing.

`secret_ids` is write-only. Saving code that calls `get_secret()` for a name not in
`secret_ids` is rejected at save time:

```json
{"type": "client_error", "errors": [{"code": "invalid", "detail": "Code calls get_secret(\"STRIPE_KEY\") but that secret is not selected for this node. Selected: none. Available in this organization: STRIPE_KEY. Select them under Secrets, or remove the calls.", "attr": "python_code.secret_ids", "context": null}]}
```

That save-time check is a convenience, not the boundary — the enforced gate runs at session
start. See [DEV_secrets_backend_guide.md](DEV_secrets_backend_guide.md) §6.

### Changing a reference needs `secrets:USE`

Every field in this section is additionally gated: **changing** which secret a resource
references requires `Permission.USE` on `secrets`, on top of whatever permission the endpoint
itself demands. It is asked on each secret by itself. Creating a resource that references a
secret counts as a change; clearing a reference needs nothing.

The reference is treated as *state*, not an operation, so the gate only fires on an actual
delta:

| Payload | Needs `secrets:USE`? |
|---|---|
| field omitted | no |
| field present, same value as persisted | no |
| field present, a new secret | **yes**, Use on that secret |
| field present, `null` or fewer secrets | no |

That distinction is what makes `POST /api/graphs/{id}/save/` workable — it resubmits the
whole graph on every save, so a caller editing an unrelated node resends every secret field
unchanged and needs nothing.

A secret the caller can view but not use is refused with `403 entity_permission_denied`, naming
every such secret of the write once. One they cannot view answers `400`, `Invalid pk "N" - object
does not exist`, like an unknown id. A caller who may act on no secret of the organization, and a
marker that names a hidden or missing secret, get a `400` in the usual error envelope, with the
field as the item's `attr`:

```json
{"type": "client_error", "errors": [{"code": "invalid", "detail": "Changing the secrets referenced here requires the \"Use\" permission on Secrets. The existing selection was left unchanged. Ask an organization admin to grant it.", "attr": "auth_secret_id", "context": null}]}
```

Nested fields are named along their dotted path (`python_code.secret_ids`).
`POST /api/graphs/{id}/save/` reports the `400` per node (the `403` refuses the whole save), the path starting with the
node's list key and position (`python_node_list.0.python_code.secret_ids`).

An `extra_headers` or `connection` marker is a secret reference too: **adding** an
`epicstaff_secret(<name>)` name to an LLM or embedding config's `extra_headers` or `connection`
needs `secrets:USE`; keeping or removing markers does not. The same goes for a marker in the
`settings` of a Python tool connected to a surface. Importing a config that carries markers
needs it as well, since every marker in a new row is new.

Pointing a resource that carries a secret at a new destination needs `secrets:USE` the same
way: an LLM or embedding config's `connection` endpoint fields (`connection.base_url`, an Azure
`deployment_id`, a cloud region or project), a decision config's `provider` and
`connection.base_url`, an OpenAI realtime config's `base_url` and an MCP
tool's `transport`. `null`, `""` and a missing key are the same destination. So does switching such a
config to a model that is sent to another provider or URL, and changing the name or provider of a
model that a config carrying a secret uses, when that sends its requests to another provider or
URL. Those refusals name the field too, with this message: *"Changing where this sends
its secrets requires the "Use" permission on Secrets. The existing value was left unchanged.
Ask an organization admin to grant it."*

Changing Python code that declares secrets needs Use on each declared secret, because the new code
reads them: its `code`, `entrypoint`, `venv_id` or `global_kwargs`, a Python tool's `variables`, a
surface connection's `settings`, and the libraries of a venv such code runs in. Copying such code or an
MCP tool with an auth secret, restoring a graph version that newly links a secret, creating a flow
from a version and restoring such code from the recycle bin need it too. An import links only secrets
the importer may use ([secret_usage.md](secret_usage.md), "Import and export").

A destination change is **not** gated for the Telegram bot key, ElevenLabs and Gemini realtime
keys and Twilio auth token, which have no user-chosen destination.

Enforcement lives in `SecretUseService`, called at each write point after validation —
mechanism, write points and coverage guarantees are in
[DEV_rbac_backend_guide.md](../rbac/DEV_rbac_backend_guide.md) §5.6.

---

## Quickstart

`POST /api/quickstart/` takes exactly one of `api_key` and `api_key_secret_id`. A raw `api_key`
always creates a new secret; `api_key_secret_id` **reuses** an existing one, counts as a secret
reference and needs `secrets:USE`; a raw `api_key` does not. Quickstart refuses with `400`, nothing
created, when the provider has no quickstart defaults or the organization's model policy blocks one
of its models.

