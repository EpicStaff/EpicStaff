# Partial Node Import / Export

## Comprehensive Technical Documentation for Developers

This document describes the partial import/export system — how it works, how it differs from full import/export, and how it is extended when new node types are added.

---

## Table of Contents

1. [System Overview](#system-overview)
2. [Key Components](#key-components)
3. [How It Works](#how-it-works)
4. [Differences from Full Import/Export](#differences-from-full-importexport)
5. [Organization Scoping & Permissions](#organization-scoping--permissions)
6. [API Endpoints](#api-endpoints)

---

## System Overview

Partial import/export allows a selected subset of nodes from a graph — together with their transitive dependencies — to be exported as a standalone file and later imported into any existing graph. Unlike a full graph export, the graph itself is never included in the output; only the chosen nodes and the entities they depend on travel in the file.

On import, the file's dependencies are created (or reused) in the active organization and committed, but the nodes and edges are **not** written to the target graph. They are returned to the client as unsaved content in the shape of `GET /graphs/{id}/`; the client adds them to the canvas, and the normal flow save persists them. Leaving the flow without saving discards them. Dependencies created by the import stay even when the user discards the nodes.

---

## Key Components

| Component | Purpose |
|---|---|
| `GraphPartialExportService` | Collects and serializes selected nodes and their transitive dependencies |
| `PartialImportService` | Creates a partial-export file's dependencies and returns its nodes and edges unsaved, prepared for an existing graph |
| `PartialImportResult` | Return value of `PartialImportService.import_data()` — the dependency `IDMapper` plus the unsaved `content` |
| `PartialExportResult` | Return value of `GraphPartialExportService.export()` — holds serialized data and any collected errors |
| `NodeRef` | Lightweight struct carrying `entity_type` + `node_id` for a single node to export |
| `LIST_KEY_TO_ENTITY_TYPE` | Maps request field names (e.g. `"task_node_list"`) to `EntityType` values; start and end nodes are left out on purpose |
| `GraphStrategy.recreate_graph_children()` | Creates nodes and edges inside an existing graph with full ID remapping (rolled back by partial import) |

---

## How It Works

### Partial Export

1. **Resolve node instances** — each `NodeRef` is looked up via its strategy's `get_instance()`. Missing nodes are added to `result.errors` and skipped; the rest continue processing.
2. **Collect dependencies recursively** — for each resolved node, `_collect()` calls `strategy.extract_dependencies_from_instance()` and recurses into every dependency. `EntityType.GRAPH` is explicitly excluded so the parent graph is never pulled into the output, and so is `EntityType.SOURCE_COLLECTION`: a pasted node links to the same knowledge collection.
3. **Include requested edges** — `Edge` records for the provided IDs are fetched and added to the collected set. Missing edge IDs are recorded as errors.
4. **Serialize** — every collected instance is serialized using its strategy's `export_entity()` (or `export_entity_org_scoped()`, when the strategy has it). Edges use `EdgeImportSerializer` directly.

Errors are **collected, not raised**. Callers should check `result.has_errors` before using `result.data`. A non-empty `result.errors` does not necessarily mean the export is unusable — it may only mean some specific nodes or edges were missing.

The output is a plain dict whose top-level keys are `EntityType` string values (e.g. `"TaskNode"`, `"LLMConfig"`) plus the special keys `"edge_list"` and `"version"` (the current `IMPORT_VERSION`, as in a full export).

**File access does not travel.** A flow's Flow files (its `GraphStorageFilePermission` rows) belong to the flow, which is never in the file, and the node serializers of the export exclude the pick fields (`graph_storage_file_permissions`, and `pre_…` / `post_…` on a Classification Decision Table node). So a node file carries no Flow files and no picks, and an import creates none: the returned nodes pick nothing, and the user picks rows of the target flow's Flow files before or after saving. The Read / Write / Delete boxes that export files of older releases carry on code nodes are ignored.

### Partial Import

0. **Convert to the current version** — the file runs through the same `VersionConverter` chain as a full import. A file with a `version` is converted from that version; a file without one (every node file written before node files carried a version, from any earlier release or internal build) is converted from version 1. Every conversion therefore leaves entries already in a newer shape as they are, and converts the top-level node lists of a node file as it does the nodes of a `Flow` entry (`exported_nodes` in `import_export/utils.py`). A version that is not a whole number, is below 1 or newer than this release, or has no conversion path is refused with 400, as on a full import. So is a file whose shape the conversions cannot read (`_shape_errors` in `import_export/preparation.py`; at most 20 errors are listed).
   The prepared file then has its "Use Default" choices resolved for the active organization (`resolve_default_model_choices`, see *"Use Default" across organizations* in [IMPORT_EXPORT_SYSTEM_DOCUMENTATION.md](IMPORT_EXPORT_SYSTEM_DOCUMENTATION.md#organization-scoping)): a CDT node or agent definition on the default keeps it when the organization has one, and otherwise takes the config its source organization's default was, when the file carries it. A carried config nothing then uses is dropped, so pasting it needs no `llm_configs:CREATE`.
1. **Collect nodes** — all node entity types present in the export data, except start and end nodes, are gathered into a flat list. Each node dict is tagged with a `"node_type"` key so `GraphStrategy._create_nodes()` can dispatch to the correct strategy.
2. **Import non-node dependencies** — entity types that are not nodes and not `GRAPH` are processed in `DEPENDENCY_ORDER`. For each entity, `find_existing()` is called first (scoped to the active organization):
   - If a match the caller can view is found in the active org it is reused (`was_created=False`) and the old ID is mapped to the existing entity's ID.
   - If no match is found, `import_entity()` creates a new instance (`was_created=True`) stamped with the active organization.
   - Before each genuinely-new create, CREATE permission is required on the dependency's resource type (see [Organization Scoping & Permissions](#organization-scoping--permissions)).
3. **Build the nodes and edges, then roll them back** — inside a nested `transaction.atomic()` (a savepoint), `GraphStrategy.recreate_graph_children()` is called with the target graph, the collected node list, and the edge list. Internally it:
   - Creates all nodes, numbered from the target graph's node-number counter.
   - Creates edges with node IDs remapped via the local `IDMapper`.
   - Remaps `next_node_id` references in decision tables, classification decision tables and Human approval nodes; a reference to a node outside the file becomes `null`.

   The new nodes, and the edges whose two ends are both new nodes, are then serialized with the same per-type serializers `GraphSerializer` uses for `GET /graphs/{id}/`, and the savepoint is rolled back. The target graph is left exactly as it was: no nodes, edges, node-number counter change, `save_version` change or last edit. Creating and rolling back reuses every node strategy's validation and normalization and the GET-graph shape without persisting anything; do not replace it with an in-memory conversion. Signal work that a node save defers with `transaction.on_commit` (webhook re-registration, schedule events, the registration of a Telegram bot) is discarded with the savepoint.
4. **Return `PartialImportResult`** — `id_mapper` maps the file's dependency ids to the rows used in the active org, and `content` holds the unsaved nodes and edges. The result builds the response's `summary` (`summary()`: the dependency summary plus the `Secret` entry, see `IDMapper.get_import_summary`) and `missing_secrets` (`missing_secrets()`), so the view only serializes them.

The whole operation runs inside one outer `transaction.atomic()` block — a failed import leaves no partial data in the database, dependencies included.

---

## Differences from Full Import/Export

| Aspect | Full export / import | Partial export / import |
|---|---|---|
| Scope | Entire entity with all dependencies | Selected nodes with their dependencies |
| Graph included in file | Yes | No |
| Target on import | New entity created | Nothing written to the graph; nodes and edges returned unsaved for the client to save |
| `ImportSettings` (preserve_uuids, replace_existing, import_labels) | Supported | Not applicable |
| Version conversion | Applied on import | Applied on import; a file without `version` is converted from version 1 |
| Labels | Exported and optionally imported | Flow labels are not exported; labels of the nodes' tools and agents travel with them |
| Flow files and picks | Not exported; the imported flow has none | Not exported; the returned nodes pick nothing |

---

## Organization Scoping & Permissions

Partial import/export are actions on the `Graph` viewset and run under the same RBAC layers as every other org-scoped endpoint.

**Active organization.** The active org is resolved from the `X-Organization-Id` header (`OrgContextService`). The target graph is fetched through the org-scoped queryset, so a graph in another org returns 404. Imported **dependencies** (agent definitions, surfaces, LLM/embedding/realtime configs, tools) are created stamped with the active org; `find_existing()` reuse is scoped to the active org, so a dependency id in the file that matches another org's row is not reused — a fresh row is created in the active org. Nodes carry no org column of their own; they are prepared against the target graph, and inherit its org once the user saves the flow.

**View-level verb gate (`HasOrgPermission`).**

| Action | Required permission |
|---|---|
| `partial-export-jobs` | `FLOWS` · `EXPORT` on that flow |
| `partial-import` | `FLOWS` · `UPDATE` on that flow (it prepares content for an existing graph and creates dependencies) |

**Per-dependency create enforcement.** Passing the view gate is not sufficient to create the dependencies an import pulls in. For every genuinely-new dependency (a `find_existing` miss), the caller must have `CREATE` on that dependency's resource type, which its strategy names (`resource_type`, or `created_resource_type(entry)` when the entry's fields decide it):

| Dependency | Resource type |
|---|---|
| Agent definition | `AGENTS` |
| Surface | `SURFACES` |
| LLM / embedding / decision / realtime configs, models and their tags | `LLM_CONFIGS` |
| Python code tool, MCP tool | `TOOLS` |
| Webhook trigger | `WEBHOOKS` |
| Virtual environment | `VENVS` |
| Custom library | `CUSTOM_LIBRARIES` |
| Label | the type its scope belongs to (`FLOWS`, `TOOLS`, `AGENTS`, `SURFACES`) |

Missing permissions are collected across the whole file and raised once as a single `403 PermissionDenied` (`"Missing CREATE permission on: <resources>. No changes were made."`). Virtual environments and custom libraries are the exception: they are written to the sandbox, so a missing permission for one refuses the import at once, before that write, and the message names only it. Reused (already-existing) dependencies need no create permission. Superadmins bypass both the verb gate and the per-dependency checks.

**Trigger nodes.** A file holding a webhook, Telegram or schedule trigger node also needs Run (`FLOWS` · `USE`) on the target flow, and so does one that lists approvers of a Human approval node (with View on Memberships); without it the whole file is refused before anything is written, for trigger nodes with `403 flow_with_trigger_nodes_requires_use_permission`.

**Secrets the file names.** A pasted Python, Webhook Trigger or Classification Decision Table node carries the names of the secrets its code declares (`secret_names`). A model config and a Python tool connection of a surface or an inline surface name secrets with `epicstaff_secret(<name>)` markers. A Telegram trigger node, a webhook trigger, a config and an MCP tool carry the name of the secret they link (`<foreign key>_name`). A file with any name in its nodes or their dependencies needs `secrets:USE` on some secret; without it the whole file is refused with `403 code_with_secrets_requires_secrets_use_permission` before anything is written. A name is bound to the live secret of that name only when the caller holds Use on that secret. The names of code are bound in the active organization and returned in the node's `python_code.secrets`, so the flow save persists them; a pasted Telegram node returns its bot key the same way, and is registered with Telegram only by that save; markers stay as written. A name with no secret creates a placeholder secret when the caller has Create, View and Use in the future secret permissions; like the other dependencies it stays even if the pasted content is discarded. `summary` gets a `Secret` entry, shaped like the other entity types, listing the placeholders created and the existing secrets found (absent when there are none); `missing_secrets` sits beside `summary` and lists every other name, a secret the caller may only view as `not_referenceable`, a hidden one as `not_found`. A new config with a marker for a viewable secret without Use refuses the import with `403 entity_permission_denied`.

**Atomicity.** The whole import runs in one `transaction.atomic()` block; a permission denial (or any error) rolls back every insert, so a rejected import leaves no partial data.

This mirrors the enforcement applied to full imports.

---

## API Endpoints

Both operations are exposed on the `Graph` viewset.

### `POST /graphs/{id}/partial-export-jobs`

Queues a background export job (`main_entity` `FlowNodes`) of selected nodes from graph `{id}`; answers `202 {"job_id"}`. Poll `GET /transfer-jobs/{job_id}/` and download the `.zip` once it completes.

**Request body** (JSON):

```json
{
  "task_node_list": [5, 7],
  "python_node_list": [3],
  "edge_list": [12]
}
```

Supported list keys: `python_node_list`, `audio_transcription_node_list`, `file_extractor_node_list`, `key_value_node_list`, `telegram_trigger_node_list`, `webhook_trigger_node_list`, `decision_table_node_list`, `classification_decision_table_node_list`, `subgraph_node_list`, `graph_note_list`, `schedule_trigger_node_list`, `knowledge_node_list`, `agent_node_list`, `task_node_list`, `human_approval_node_list`. At least one node is required; `edge_list` is optional.

The job (`FlowNodesExportDefinition` in `tables/import_export/export_definitions.py`) converts these keys to `NodeRef` objects using `LIST_KEY_TO_ENTITY_TYPE` defined in `tables/import_export/services/partial_export_service.py`, then calls `GraphPartialExportService.export()`. A node or edge id outside the graph's organization fails the job with `not_found`.

**Result**: the job's archive holds `export.json` with the serialized nodes and their dependencies; dependencies left out for missing export rights are listed in the job's `result.excluded`.

### `POST /graphs/{id}/partial-import`

Prepares the nodes of a partial-export file for pasting into graph `{id}`. Dependencies are created and committed; nodes and edges are not saved.

**Request body**: multipart/form-data upload of the `.zip` a `partial-export-jobs` job produced, or the plain `.json` of an older partial export. A `.zip` carrying knowledge collections is refused with `400 use_import_job`.

**Response**: `200` with

```json
{
  "content": {
    "python_node_list": [
      {"id": 901, "node_name": "Pasted python", "node_number": 4, "graph": 12,
       "python_code": {"id": 77, "code": "def main(): ...", "entrypoint": "main"}}
    ],
    "decision_table_node_list": [],
    "edge_list": [{"id": 55, "start_node_id": 900, "end_node_id": 901, "graph": 12}]
  },
  "summary": {"LLMConfig": {"total": 1, "created": {"count": 1, "items": []}, "reused": {"count": 0, "items": []}}, "warnings": []},
  "skipped": [],
  "missing_secrets": []
}
```

(Abridged: every node and edge carries all the fields `GET /graphs/{id}/` returns.)

`content` has every node-list key of `GraphSerializer` plus `edge_list` (`[]` when empty), in the `GET /graphs/{id}/` shape. Its ids — node ids, edge ids and nested ids such as `python_code.id`, agent-node task ids or classification-decision-table prompt ids — were rolled back and never exist in the database: the client must treat every node, edge and nested row as new. `node_number`, `created_by`, `last_edited_by`, `last_edited_at`, `created_at`, `content_hash` and every id in `content` are provisional values from those rolled-back rows; the flow save assigns the real ones. Edge ends and decision-table `next_node_id` references point at node ids inside `content`. `summary` is the dependency summary built from the `IDMapper`, plus the `Secret` entry when the paste created or found a secret. `skipped` lists the file's entries left out (`{entity_type, entity_id, name, reason}`): unsupported, switched off, or on a model provider this server does not have.

Returns `403` if the caller lacks `FLOWS.UPDATE` on the graph, lacks `CREATE` on any resource type an imported dependency would create, lacks Run on the graph for a file with trigger nodes or approvers, or holds `SECRETS.USE` on no secret for a file that names secrets (see [Organization Scoping & Permissions](#organization-scoping--permissions)); nothing is written in that case. A graph in another organization, or one the caller cannot view, returns `404`.

---

> **Note:** Partial import/export uses the same strategy registry as full graph export. A new node type is available for partial export/import once its strategy is registered in `tables/apps.py`, its type is in `NODE_ENTITY_TYPES_IN_ORDER` (`import_export/constants.py`) and in `NODE_RELATIONS` (`tables/import_export/strategies/nodes/node_maps.py`; a type missing there is skipped on import), its list key is in `LIST_KEY_TO_ENTITY_TYPE` (`tables/import_export/services/partial_export_service.py`), and `GraphSerializer` has its node list. No changes to the logic of `GraphPartialExportService` or `PartialImportService` are needed.
