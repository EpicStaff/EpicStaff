# Secret Usage

Deleting a secret always succeeds and breaks things without a warning. It moves the secret to the
recycle bin, where it no longer resolves; the later purge clears every link to it (every FK is
`on_delete=SET_NULL` and the `PythonCode.secrets` M2M rows disappear). While the
secret is in the bin, the next run that needs it fails; after the purge, a config that used it
simply has no credential. Secret Usage exists so the UI can tell the user
what they are about to break, because the database will not.

Two surfaces, backed by one registry:

- `usage_count` on every `/api/secrets/` row — "how many things reference this, and how many
  of them can I actually see?"
- `GET /api/secrets/{id}/usage/` — "*which* things, exactly — limited to what I can see."

Both are **permission-filtered**: a caller only sees the resources they hold READ on. See
§2 and §3.

Endpoint shapes are in [secrets_endpoints.md](secrets_endpoints.md).

---

## 1. The source registry

`tables/services/secrets/usage_sources.py` — `usage_sources()`: `TABLES_USAGE_SOURCES` plus the
sources other apps add from their `ready()` with `register_usage_sources` (the voice sources
are `REALTIME_USAGE_SOURCES` in `realtime/services/secret_use.py`), currently **16**
`UsageSource` entries in all (`test_every_secret_referencing_field_is_registered_or_exempt` fails
when a model gains a `Secret` reference that is neither registered nor exempt — if this table
and the registry disagree, the registry is right and this table is stale). One dataclass describes every place the platform can reference a
`Secret`, so adding a reference site is a registry entry rather than a new query.

| Model | Category | Shape | `code_field` | `rbac_resource_types` |
|---|---|---|---|---|
| `LLMConfig` | `llm_configs` | named | — | `{llm_configs}` |
| `DecisionConfig` | `llm_configs` | named | — | `{llm_configs}` |
| `EmbeddingConfig` | `llm_configs` | named | — | `{llm_configs}` |
| `OpenAIRealtimeConfig` (`api_key_secret`) | `llm_configs` | named | — | `{llm_configs}` |
| `OpenAIRealtimeConfig` (`transcription_api_key_secret`) | `llm_configs` | named | — | `{llm_configs}` |
| `ElevenLabsRealtimeConfig` | `llm_configs` | named | — | `{llm_configs}` |
| `GeminiRealtimeConfig` | `llm_configs` | named | — | `{llm_configs}` |
| `McpTool` | `tools` | named | — | `{tools}` |
| `TelegramTriggerNode` | `flows` | node | — (FK site) | `{flows}` |
| `TwilioChannel` | `channels` | named | — | `{voice}` |
| `WebhookTriggerAuth` | `channels` | named | — | `{llm_configs}` + conditional `{flows}` |
| `PythonNode` | `flows` | node | `python_code` | `{flows}` |
| `WebhookTriggerNode` | `flows` | node | `python_code` | `{flows}` |
| `ClassificationDecisionTableNode` | `flows` | node | `pre_python_code` | `{flows}` |
| `ClassificationDecisionTableNode` | `flows` | node | `post_python_code` | `{flows}` |
| `PythonCodeTool` | `tools` | named | `python_code` | `{tools}` |

The five declaration sites are generated from `PYTHON_CODE_SITES` via
`_from_python_code_site`, **the same tuple the declaration validator walks**. That sharing is
deliberate: the two features cannot drift on which code sites exist. The risk is asymmetric
— a site missed by the usage sources is a wrong number on a dashboard, while a site missed by
the validator is a hole in the allow-list.

`org_path` is how each source reaches the org (`org_id`, `graph__org_id`, or `None` for
hybrid resources like `PythonCodeTool` that must be scoped with `org_visible_queryset`
because built-ins carry `org=NULL` and an `org_id` filter would hide them).

`id_field` is the ORM path to the id a named source reports and counts by. It defaults to the
row's own `pk`; a source whose name comes through a relation points it at that relation
instead — `WebhookTriggerAuth` reports `trigger_id` (its name is `trigger__path`) and
`TwilioChannel` reports `channel_id`, the parent `RealtimeChannel` (its name is
`channel__name`). Flow sources ignore it: they are identified by graph.

`epicstaff_secret(<name>)` markers bind a secret by name, not by a relation, so they have their own
list, `MARKER_USAGE_SOURCES`: the `extra_headers` and `connection` of `LLMConfig` and
`EmbeddingConfig`. A marker in the `settings` of a surface's Python tool is not counted.

---

## 2. Permission-filtered counting: `usage_count`

`usage_count` is `{"readable": int, "hidden": int}`, not a single integer.

### 2.1 Why the count is split in two

Different sources answer to different RBAC resource types, and a secret is typically
referenced from more than one — an `LLMConfig` and a flow, say. A caller may hold
`flows:READ` without holding `llm_configs:READ`, so a single number cannot answer both
questions the UI has to ask: *how much of this can I inspect?* and *how much breaks if I
delete it?*

`readable` and `hidden` partition one distinct-resource count (§2.4) into what the caller can
and cannot see. The split concerns **who is told about which resource**, never how many are
counted: `readable + hidden` is the total number of distinct resources referencing the
secret, identical for every caller in the org.

### 2.2 `UsageSource.rbac_resource_types` — the static case

Every source declares which RBAC resource types grant visibility of it, as a
`frozenset[str]` of `ResourceType` values (`rbac/models/enums.py`):

```python
UsageSource(
    model=LLMConfig,
    ...,
    rbac_resource_types=frozenset({RBAC_LLM_CONFIGS}),
)
```

For 15 of the 16 sources this is the whole story: the caller sees the source if
`readable_types & source.rbac_resource_types` is non-empty, where `readable_types` is every
resource type the caller's `EffectivePermissions` holds READ on
(`SecretUsageService.readable_types`).

### 2.3 `conditional_paths` — the row-level case

One source, `WebhookTriggerAuth`, needs more than a static type set.
It points at a `WebhookTrigger`, which is reachable two ways:

- directly, for a caller with `llm_configs:READ` — **unconditional**, whatever references the row.
  The trigger's own endpoint is gated `webhooks:READ`, which this source does not count
- a graph node that references it, gated `flows:READ` — **conditional** on a live node
  actually existing

Because the node back-references are `on_delete=SET_NULL`, an orphaned trigger (its
node deleted, the FK nulled instead of the row cascading) is a real, reachable state — not a
hypothetical. A `flows:READ`-only caller has no route to an orphaned trigger at all, so
treating `flows` as an unconditional grant for this source would let the detail payload
(§3) name a resource the caller cannot actually open.

`ConditionalPath.exists(org_id=)` is an `EXISTS` subquery checked per row —
`WebhookTriggerNode`/`TelegramTriggerNode` (`flows`), each scoped to the same org and
excluding soft-deleted rows explicitly
(`active=True` — a related-model `.filter()` does not apply the model's default
manager, so this has to be stated, not inherited).

`UsageSource.readability(readable_types=, org_id=)` returns `READABLE_ALWAYS`,
`READABLE_NEVER`, or — only when a conditional path is what grants visibility — a `Q`
evaluated per row.

### 2.4 One union, one boolean column

`counts()` is one combined query over the sources of §1 plus a fixed three for the markers. Each source's `count_pairs()` projects three columns —
`(secret_id, resource_key, is_readable)`:

```python
first, *rest = [
    source.count_pairs(org_id=..., secret_ids=..., readability=source.readability(...))
    for source in usage_sources()
]
for secret_id, usage_key, is_readable in chain(first.union(*rest), *marker_pairs):
    (readable_keys if is_readable else hidden_keys)[secret_id].add(usage_key)
```

`is_readable` is `Value(True)`/`Value(False)` whenever `readability()` resolved statically —
no SQL, decided once from the caller's bitmask — and the `Q` wrapped in `ExpressionWrapper`
only when a conditional path is what grants visibility. That is at most the webhook
source, and not even that for a caller holding `llm_configs:READ`, since its
unconditional set matches first. Permission-awareness therefore costs nothing in query
count — it is one extra column on a single `UNION`, not an extra pass.

**The tie-break.** One resource can yield its key from several rows (a config using the
secret by API-key FK and by `epicstaff_secret(...)` marker). Should those rows ever disagree
on readability, that one key is produced as both readable and hidden. Rule: **a key present
in both buckets counts once, as readable** —

```python
hidden = len(hidden_keys[secret_id] - readable_keys[secret_id])
```

— so `readable + hidden` equals the distinct-key total exactly, never double-counting a
contested key.

### 2.5 The unit of counting is the resource, and for flows that means the flow

`_key_expression()` produces:

- flows → `flows:<graph_id>` — **the graph, not the node**
- everything else → `<category>:<resource_type>:<id>`, the id from `id_field` (§1)

So a secret used by three different nodes in one flow counts as **1** in whichever
bucket the caller's flow access puts it in. A standalone resource is keyed by id, not by
name, because names are not unique for every model (voice configs, Twilio channels): two
same-named configs using the secret are **2** usages. The marker sources build the same key
in Python (`MarkerUsageSource._usage_key`), so a config using the secret by FK and by marker
is still one key. The `openai_realtime_config` and `openai_realtime_transcription_config`
sources are two resource types, so one voice config using the secret for both keys is 2.

### 2.6 Scoping, and why there are two entry points

`counts(org_id=, effective=, secret_ids=None)`:

- `secret_ids=None` → every secret in the org. One query to look them up, then the union.
  This is what the **list** endpoint wants.
- explicit → skips the lookup entirely and narrows the union's `IN` list. **One query fewer.**

`count_for(secret=, effective=)` is the single-secret entry point:

```python
def count_for(self, *, secret: Secret, effective) -> UsageCounts:
    return self.counts(org_id=secret.org_id, effective=effective, secret_ids={secret.pk})[secret.pk]
```

`UsageCounts` is a frozen dataclass — `readable: int`, `hidden: int`. There is no
`if len(ids) == 1` branch anywhere. One secret and five hundred take the same code path with
a different argument.

`effective` is a **required** keyword everywhere, deliberately with no permissive default —
a default granting everything would let a forgotten call site silently return unfiltered
counts while passing every static check.

### 2.7 How the two endpoints choose

Driven by DRF's `many=True`, not by a view inspecting `self.action`:

```python
class SecretUsageCountListSerializer(serializers.ListSerializer):
    def to_representation(self, data):
        org_id = self.context["view"].get_active_org_id()
        effective = _effective_for(context=self.context)
        self.context["usage_counts"] = SimpleLazyObject(
            lambda: secret_usage_service.counts(org_id=org_id, effective=effective)
        )
        return super().to_representation(data)
```

`SecretSerializer.Meta.list_serializer_class` points at it, so it exists **only** when the
serializer is instantiated with `many=True`. Then:

```python
def get_usage_count(self, secret) -> dict:
    counts = self.context.get("usage_counts")
    if counts is None:
        counts = {
            secret.pk: secret_usage_service.count_for(
                secret=secret, effective=_effective_for(context=self.context)
            )
        }
    return {"readable": counts[secret.pk].readable, "hidden": counts[secret.pk].hidden}
```

A list gets one prepared map; retrieve and create never go through the list serializer, so
there is no map and they resolve permissions and count their own secret directly. This works
because `ListSerializer.__init__` calls `child.bind(...)`, making the child's `.context` and
the list serializer's `.context` **the same dict**.

`_effective_for` (`tables/serializers/model_serializers/secret_serializers.py`) resolves the
requesting user's `EffectivePermissions` in the active org via `PermissionResolver` —
`HasOrgPermission` does not stash this on the request, so the serializer resolves it itself,
the same pattern `SecretUseService` uses
([DEV_rbac_backend_guide.md](../rbac/DEV_rbac_backend_guide.md) §5.6).

`SimpleLazyObject` keeps an empty page from paying for a query nothing will read. The load-
bearing test is `test_list_reports_counts_with_one_usage_sweep`: `get_usage_count` is a
`SerializerMethodField` and runs per row, so if the memoisation broke it would be one union
per secret instead of one per request.

The map is indexed directly rather than `.get(pk, ...)` — `counts()` seeds every id it was
given, so a missing key means the service and the queryset disagree, and a `KeyError` says so
instead of rendering it as "unused".

---

## 3. The detail payload

`summary(secret=, effective=)` returns:

```json
{
  "readable_total": 3,
  "hidden_total": 1,
  "categories": [
    { "key": "flows", "items": [ { "id": 12, "name": "Payments flow", "nodes": [...] } ] },
    { "key": "tools", "items": [ { "id": 7, "name": "Stripe refund", "type": "mcp_tool" } ] },
    { "key": "llm_configs", "items": [ { "id": 3, "name": "gpt-4o prod", "type": "llm_config" } ] }
  ]
}
```

Categories are emitted in the fixed `CATEGORY_ORDER` (`flows`, `tools`, `llm_configs`,
`channels`). A category is present only when it has items — an unused secret returns
`{"readable_total": 0, "hidden_total": 0, "categories": []}` and the frontend never renders
an empty group.

**A category the caller cannot read is omitted the same way an empty one is** — never
returned with an empty `items` array, and never distinguished from "unused." That is
deliberate: this endpoint returns resource *names*, so a category present-but-empty would
disclose *which kind* of resource is hiding the secret to a caller who cannot see it.

`readable_total` is the number of items actually listed across `categories`.
`hidden_total` comes from `count_for()`'s `hidden` bucket, **not** from counting anything
`_collect()` gathered — see §3.4 for why that costs a second sweep and why that cost is
accepted rather than avoided.

### 3.1 `_collect` skips unreadable sources before querying, not after

```python
for source in usage_sources():
    readability = source.readability(readable_types=readable_types, org_id=org_id)
    if readability == READABLE_NEVER:
        continue
    by_shape[source.detail_shape].append((source, readability))
```

A `READABLE_NEVER` source never reaches `named_rows`/`node_rows`, and a
conditional source's rows are filtered (`readable_scoped`, which applies the `Q` as
`.filter()`) before any name is fetched. Nothing readable-but-not-shown ever leaves the
database — the omission in §3 happens at the query, not by discarding rows in Python.

### 3.2 Two query shapes, not sixteen

`_collect` groups sources by `detail_shape` and unions each group:

| Shape | Sources | Columns |
|---|---|---|
| named | up to 11 (fewer when some are `READABLE_NEVER` for this caller) | `(secret_id, category, resource_type, resource_id, name)` |
| node | 5 | `(secret_id, node_type, graph_id, graph_name, node_id, node_number, node_name, code_field)` |

Sources within a shape already share a column list, so each group unions as-is — no NULL
padding, which is why this beats one sixteen-branch union. Per-source constants
(`node_type`, `code_field`) are projected as columns so the assembler can tell which source a
row came from.

> **`Cast(..., output_field=TextField())` on every name column is required, not cosmetic.**
> `custom_name` is `TextField` on some configs but `CharField` on others, and `name` is
> `TextField` on `PythonCodeTool` but `CharField` on `McpTool`. An uncast union raises
> `FieldError: Expression contains mixed types`.

### 3.3 Ordering is explicit because `UNION` has none

SQL guarantees no row order from a `UNION`, so `_flow_items` and `_named_items` sort
explicitly — flows by `(name, id)`, nodes by `(name, node_number, node_type, code_field, id)`, named items by
`(name, type, id)`. A named item is one distinct `(type, id)`: the FK and marker rows of one
config collapse into it, while same-named resources stay separate items. Without this, two identical calls could return differently-ordered payloads.
`TestSummaryIsDeterministic` covers it.

### 3.4 Why `summary()` costs a second sweep

`_collect` only ever sees readable rows (§3.1), so it cannot supply `hidden_total` — nothing
hidden was fetched to count. `summary()` gets it from a full `count_for()` call instead:

```python
counts = self.count_for(secret=secret, effective=effective)
return {
    "readable_total": sum(len(c["items"]) for c in categories),
    "hidden_total": counts.hidden,
    "categories": categories,
}
```

This is a deliberate, known trade-off, not an oversight: the alternative — running one
unfiltered `_collect()` and partitioning the result in Python — would pull the *names* of
hidden resources into memory to throw them away, one refactor away from a bug that serializes
them. Paying for a second sweep to keep those names out of process entirely is the security-
preferred choice.

### 3.5 `code_field`: which block uses the secret

Every flow node carries `code_field`, so the frontend never branches on node type to know
whether to look for it:

| Value | Meaning |
|---|---|
| `python_code` | the node's single code block (python, webhook-trigger) |
| `pre_python_code` / `post_python_code` | a classification decision table's two independent declarations |
| `null` | an FK site — `telegram-trigger` references the secret by foreign key and declares nothing in code |

A decision table declares its pre and post blocks **independently**, so such a node appears
**once per declaring block** and the two entries share an `id` and a name:

```json
"nodes": [
  { "id": 51, "node_number": 4, "name": "classify", "node_type": "classification-decision-table", "code_field": "post_python_code" },
  { "id": 51, "node_number": 4, "name": "classify", "node_type": "classification-decision-table", "code_field": "pre_python_code" }
]
```

`code_field` is one of the columns the `UNION` compares, not decoration — it is what
stops those two rows from deduping into one entry that cannot say which block is involved.
The count is unaffected (§2.5): still one flow, still one distinct key.

The block is deliberately **not** encoded into `node_type` (e.g.
`classification-decision-table:pre`). That string is a wire contract mapped to the frontend's
`NodeType` enum, and splitting it would break icon and label lookup.

---

## 4. Usage is *declaration*, not mention

For code sites, a secret is "used" when it is in `PythonCode.secrets` — the allow-list — not
when the code happens to mention its name. A node whose code calls `get_secret("K")` without
declaring `K` is **not** reported as a user of `K`; it is a node that will fail the allow-list
gate at session start.

This matters for deletion safety: the question is "what is authorised to read this", and that
is exactly what the declaration records.

---

## 5. Graph versioning

Version snapshots are built through the **import/export** strategies, which never write a
`Secret` id, only names that a restore ignores (`NoSecretBinding`). Saving
and restoring a version therefore used to wipe every declaration on the graph — and with the
allow-list enforcing at session start, a restored flow came back refusing to run.

`GraphVersioningManager` now records the declarations itself, in a `secret_declarations`
snapshot key, and re-links them on both `restore` and `create-graph`.

Four decisions worth knowing:

- **Names, not ids.** A secret that was deleted and created again has a new id, so an id would
  dangle while a name survives it.
- **Its own snapshot key, not the export file's.** Import/export never carries a Secret PK
  (`tests/import_export_tests/test_secret_export_exclusion.py` locks that in), and it carries
  declarations by name with different rules (see "Import and export" below): live secrets
  only, and a missing name may create a placeholder. Versioning is same-graph, same-org,
  in-place, and re-links a secret in the recycle bin, so it keeps `secret_declarations`.
- **Correlated through `node_mapper`.** The restore wipes and recreates nodes with fresh ids,
  so old snapshot ids mean nothing without remapping. (`BaseNode.node_name` has no unique
  constraint, so names are not a usable key here; node ids come from one shared sequence, so
  they are.)
- **Fail-closed.** A secret purged since the snapshot or a node dropped by dependency
  filtering yields a `secret_declaration_dropped` warning
  in the response's existing `warnings` list and **no link** — never a guess. Under-declaring
  costs a precise `UndeclaredSecretError` at session start; over-declaring would authorise a
  node for a credential nobody granted it.

Snapshots saved before this existed have no `secret_declarations` key and restore exactly as
they did, with nothing to re-link.

### Import and export

An export file carries the declarations of Python code by name, so an imported flow or tool
does not come back refusing to run. The five code sites share one serializer
(`PythonCodeImportSerializer`): the Python node, the Webhook Trigger node, the pre- and
post-computation code of the Classification Decision Table node, and the custom tool.

A file also names secrets in `epicstaff_secret(<name>)` markers, exported as written: in the
`extra_headers` and `connection` of LLM and embedding configs, the `connection` of decision
configs, and the `settings` of the Python tool connections of surfaces and inline surfaces. The
gate, the lookup, the result and the review below apply to them too. A marker is text, so nothing is
linked: the import makes sure that the secret exists (`SecretDeclarationBinder.require`), also for
a config or surface it reuses, which holds the same markers.

A secret linked by foreign key travels as its name, under `<foreign key>_name`
(`tables/import_export/linked_secrets.py`):

| Entity | Keys in the file |
|---|---|
| LLM, embedding, decision and voice configs | `api_key_secret_name`; an OpenAI voice config also `transcription_api_key_secret_name` |
| MCP tool | `auth_secret_name` |
| Webhook trigger | `auth_kind` and `auth_secret_name`, both null without a secret to name |
| Telegram trigger node | `telegram_bot_api_key_secret_name` |

The value is null for no secret, a binned or a system one; a file without the keys imports as
before. The names are decided only for an entity the import creates: a reused one keeps its own
secret. A decision config that an LLM answers, or whose provider this server lacks, takes no key.
The gate, the lookup, the result and the review below apply to these names too; `field` in
`missing_secrets` is then the foreign key (`api_key_secret`). `TwilioChannel` is not exported.

- **Export.** Each code entry has `secret_names`: the sorted names of the live secrets it
  declares. Never an id or a value, and never a system secret or one in the recycle bin.
- **Why not parse the code on import.** The declaration is an allow-list, so a computed name
  (`get_secret(f"KEY_{env}")`) works at run time but is invisible to the parser, and parsing
  would let the file decide which secrets a node may read without the gate below.
- **Gate.** A bound secret hands the importer code that reads it, and a marker or a linked API
  key sends it to the address the file gives. A file with any name needs `secrets:USE` on some secret; without
  it the import is refused with `403 code_with_secrets_requires_secrets_use_permission` before anything is written. This
  holds for a file import, an import job (at upload and when it runs) and pasted nodes. A file
  with no names needs nothing.
- **Binding.** Each name is resolved in the importing organization only:

  | The organization has | Result |
  |---|---|
  | a live secret with that name, and the importer holds Use on it | bound |
  | a live secret the importer may view but not use | not bound, reason `not_referenceable` |
  | a live secret the importer cannot view | not bound, reason `not_found` |
  | none, and the importer has Create, View and Use in the future secret permissions | a secret is created with a placeholder value (`is_placeholder: true`) and bound |
  | none, and the importer lacks one of these or is a plugin's service account | not bound, reason `not_found` |
  | a name `validate_secret_name` rejects | not bound, reason `invalid_name` |
  | a secret a plugin's service account did not create | not bound, reason `not_referenceable` |
  | a live secret whose value cannot authenticate the webhook trigger naming it | not linked, the trigger is created without auth, reason `unsuitable_value` |

  A secret in the recycle bin counts as none; restoring it after the import created one of the
  same name renames it (`<name>-2`). A secret the importer cannot view is always `not_found`, never
  `not_referenceable` or `unsuitable_value`, like a name no secret has when the importer may not
  create one. A marker is text that is resolved when a run starts, so a new config or tool
  connection with one is also checked as any save of it is: a marker for a viewable secret without Use refuses the import
  (`403 entity_permission_denied`), one for a hidden secret answers `400` as for a missing one.

- **Result.** The import summary has a `Secret` entry, shaped like every other entity type
  (`total`, `created`, `reused`, items carrying only `id` and `name`). `created` lists the
  placeholder secrets the import created. `reused` lists, sorted by name and once each, the
  secrets that already existed and that the import bound to code or linked, or that a marker
  names, including a secret another request created between the lookup and the placeholder insert. The entry is
  absent when the import created and found nothing. Beside it, `missing_secrets` is always
  present (`entity_type`, `name`, `field`, `secret_name`, `reason`). Pasted nodes put the
  `Secret` entry inside `summary` and `missing_secrets` beside `summary`. A created secret
  holds the placeholder until someone enters the real value in the Secrets list, where
  `is_placeholder` shows it with a "Needs value" badge until then; a flow that runs before that
  sends the placeholder. Triggers do not: with a placeholder as its auth secret a webhook trigger
  answers 401 to every request, and a Telegram node with a placeholder bot key or trigger secret is
  not registered (blocker `secret_needs_value`). Setting the real value turns both on. An import that
  replaces a flow in place does not put a placeholder over a bot key that works: the node keeps the
  key it had.
- **Review.** The import review (`import/inspect/`) lists a flow node's names per code field
  (`{"pre_python_code": [...], "post_python_code": [...]}`) and a tool's as one list. It also
  answers `creates_missing_secrets` (whether this caller's import would create placeholders:
  only with Create, View and Use in the future secret permissions, never for a plugin's service account) and
  `secret_outcomes`: for every name the import would decide, what it would do with it right now
  (`bound`, `created`, or one of the reasons above), decided by the same rules as the binding
  and writing nothing. The names of the code and links of an entity the import would reuse are
  left out, by the same reuse rule as the import, which reuses only an entity the importer can view (see "Reused entities" below). `bound` says that
  the secret exists, not that its value suits: `unsuitable_value` is known only on import. `secret_outcomes` is `null` for a
  caller without `secrets:READ` or `secrets:USE`. `secret_names` lists, for every caller, the names
  the file's entries give, less those of entries no import takes; it is read from the file alone, so
  it tells nothing about which secrets exist. In the dialog an MCP tool or a config that names
  secrets needs a review, as code does: importing before everything was reviewed asks for a
  confirmation. The entry shown when the dialog opens counts as reviewed. The review never refuses
  for a missing secrets permission; the import does.
- **Reused entities.** A custom tool, config, MCP tool or webhook trigger the import reuses is
  not written, so it keeps the declarations and the secret it has. Importing over a flow recreates
  its Telegram nodes: a node takes the key the file names, else the one of the node it replaces.

---

## 6. Changing a reference vs. reading one: `secrets:USE`

Everything above governs who can **see** that a secret is referenced. A separate mechanism,
`SecretUseService` and its per-entity `check_<entity>_write` functions, governs who can
**change** which secret a resource references, or where a secret-bearing resource sends it —
documented in [DEV_rbac_backend_guide.md](../rbac/DEV_rbac_backend_guide.md) §5.6, not here,
because it is a write-point permission check rather than part of the usage/counting registry.
The short version: a reference is treated as *state*, not an operation — omitted from a
payload or resent unchanged needs nothing; actually changing it requires `secrets:USE`. This
is what makes the check usable from a bulk graph save, which resubmits the whole graph on
every save.

If you are adding a new secret-referencing field, both mechanisms need updating — see §7,
step 5, and the RBAC guide section above.

---

## 7. Adding a source

1. Append a `UsageSource` to `TABLES_USAGE_SOURCES` (a model of another app: to that app's
   sources, registered from its `ready()` with `register_usage_sources`) with `model`, `secret_path`, `category`,
   `org_path`, `name_field`, and — for flow nodes — `node_type` and `code_field`.
   A declaration site should instead be added to `PYTHON_CODE_SITES`, which generates its
   source automatically **and** brings the allow-list validator along.
2. **Declare `rbac_resource_types`.** It is a required field with no default, on purpose —
   registering a source without a visibility decision is a bug, not a permissive default. Use
   the `ResourceType` that the source's own endpoint (or nesting serializer) is actually gated
   on. If the resource is reachable through more than one gate — as `WebhookTriggerAuth`
   is — see §2.3 before picking a single type.
3. Check which `detail_shape` it lands in. If it introduces a third column shape you must
   add a projection method, an assembler, and entries in `SHAPE_PROJECTIONS` /
   `HITS_ASSEMBLERS` — otherwise the union will fail on mismatched columns.
4. `Cast(..., output_field=TextField())` any name column (§3.2).
5. Gate the field with a secret Use check too if it is writable — see §6. A usage source
   only makes deletion-safety honest; it does not gate who may repoint the reference.
6. Confirm `tests/services_tests/test_secret_usage_source_coverage.py`,
   `tests/services_tests/test_secret_usage_sources.py` and
   `tests/services_tests/test_secret_usage_permission_filtering.py` still pass — they assert
   the registry covers every declared site, that each shape's column count is consistent, and
   that the new source's readability resolves correctly for at least one role that can see it
   and one that cannot.
7. If the new model is a graph child that versioning wipes, teach
   `collect_secret_declarations` / `restore_secret_declarations` about it too.
