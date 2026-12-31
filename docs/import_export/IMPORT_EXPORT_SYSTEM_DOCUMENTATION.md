# Import/Export System Documentation

## Comprehensive Technical Documentation for Developers

This document provides detailed technical documentation for the Import/Export system, including architecture, workflows, and steps to add new entities or nodes.

---

## Table of Contents

1. [System Overview](#system-overview)
2. [Key Components](#key-components)
3. [How It Works](#how-it-works)
4. [Adding New Entities](#adding-new-entities)
5. [Adding New Nodes](#adding-new-nodes)
6. [Node numbers](#node-numbers)
7. [IDMapper Functionality](#idmapper-functionality)
8. [Version Conversion](#version-conversion)

---

## System Overview

The `import_export` Django app (`src/django_app/import_export/`) is the framework for importing and exporting entities: the file format and its version conversions, the strategy registry, the export, import and inspect services, the transfer jobs and their endpoints. It knows no entity of its own. Each app that owns a model writes that model's serializer and strategy and registers them, with any hooks the entity needs, from its own `AppConfig.ready()`.

### Where the code lives

| Path | Holds |
|---|---|
| `import_export/` | The framework: `enums.py` (`EntityType`), `constants.py` (`IMPORT_VERSION`, `DEPENDENCY_ORDER`, `NODE_ENTITY_TYPES_IN_ORDER`), `registry.py`, `strategies/base.py`, `hooks.py`, `id_mapper.py`, `archive.py`, `preparation.py`, `permissions.py`, `services/`, `version_conversions/`, `transfer_jobs/` (the `TransferJob` jobs, `export_definitions.py`), `views/`, `serializers.py`, `models.py` (`TransferJob`) |
| `ai_models/import_export/` | LLM and embedding models and configs, decision config, their tags |
| `agents/import_export/` | Agent definitions and surfaces, the agent-definition export definition and import-job route |
| `proxies/import_export/` | Venvs and custom libraries |
| `tools/import_export/` | Python code tools and MCP tools, the composite `Tools` main entity |
| `knowledge/import_export/` | Knowledge collections (archive members, `include_knowledge`), the collection import-job route |
| `realtime/import_export.py` | The three voice configs |
| `tables/import_export/` | Flows and every node, sessions, labels, audit filter presets, webhook triggers, flow tags, partial (copy-paste) import and export, `default_model_choices.py`, the import guards, the flow import-job route |

**Framework boundary.** No module under `import_export/` imports a model of `tables` or of a domain app (`agents`, `ai_models`, `tools`, `proxies`, `knowledge`, `realtime`). It may import `rbac`, `tables.models.base_models`, the user model through `get_user_model()` and `tables` infrastructure (storage, Redis, throttles, streaming, serializer utils). Where the framework needs something entity-specific, it asks the entity's strategy or a registry. `tests/import_export_tests/test_framework_boundary.py` enforces this.

---

## Key Components

| Component   | Purpose                                                                 |
|-------------|-------------------------------------------------------------------------|
| Serializers | Define how data is serialized and deserialized for each entity.         |
| Services    | Core logic for importing (`import_service.py`) and exporting data.      |
| Strategies  | Define specific behaviors for importing and exporting entities.         |
| Utilities   | Helper functions and constants to support import/export operations.     |
| Registry    | Maintains a registry of all entities that can be imported or exported.  |
| Version Conversion | Migrates export JSON files from older versions to the current `IMPORT_VERSION` on import.  |

---

## How It Works

The import/export process follows these steps:

1. **Entity Registration**: Each entity that supports import/export has its own strategy in its owner app's `import_export/strategies/` directory (see [Where the code lives](#where-the-code-lives)). The owner app registers it with `entity_registry.register(...)` from its `AppConfig.ready()`.
2. **Data Serialization/Deserialization**: During import, data is deserialized using the appropriate serializer. During export, data is serialized into the desired format. Serializers are used almost exclusively for data representation, while object creation logic resides in strategies. Avoid specifying fields directly in serializers; use `__all__` or `exclude` to ensure new fields are automatically handled.
3. **Processing**: The import/export services use the registered strategies to process the data, including validation, transformation, and any entity-specific logic.
4. **Completion**: The processed data is either saved to the database (import) or written to a file or external system (export).

---

## Organization Scoping

Imports run in the caller's **active organization** (resolved at the endpoint and
threaded as `org_id` through `ImportService` into every strategy). Both reuse and
creation are organization-scoped:

- **Reuse (`find_existing`)** is filtered by `strategy.get_org_scope_q(org_id)`:
  - **Strict** resources (AgentDefinition, Surface, LLM/Embedding/Decision/Realtime
    configs, McpTool, SourceCollection, Venv, CustomLibrary, Label) match only rows in
    the active org — `Q(org_id=org_id)`.
  - **Hybrid** resources (provider models, PythonCodeTool) match shared built-in
    rows **or** custom rows in the active org — e.g.
    `Q(is_custom=False) | Q(org_id=org_id)` (models) /
    `Q(built_in=True) | Q(org_id=org_id)` (python tools).
  - **WebhookTrigger** is org-scoped directly — `Q(org_id=org_id)`. A live
    `path` is unique within its org (`unique_live_webhook_path_per_org`), so
    `find_existing` looks for the exact path in the importing org only. The same
    path in another org changes nothing: the import creates the trigger under its
    own path. `create_entity` adds a suffix (`<path>-2`, then `-3`, …) only when
    the importing org already has a live trigger on that path. Paths are unique
    across orgs only among live triggers with `legacy_path_route=True`, which an
    imported trigger never has.
  - **Tags** are global and never scoped (default `Q()`).
- **Creation (`create_entity`)** stamps the active org, overriding any `org`
  carried in the export file. Org-scoped serializers that have a `(org, name)`
  uniqueness validator must receive the active org in their input data (e.g.
  `data={**data, "org": org_id}`) so the validator checks the target org, not the
  source org. A newly-created **hybrid** row is created as custom + org-owned
  (`is_custom=True` / `built_in=False`) — imports never create global built-ins.
- **Naming** uniqueness (`ensure_unique_identifier`) is checked within the active
  org. A provider model is never renamed: the import reuses the org's own row of the
  same name and provider.

`get_org_scope_q` returns `Q()` when `org_id is None`, so direct/internal callers that
do not pass an org are unaffected. The exceptions are labels, which refuse such an
import, and agent definitions and surfaces, which fall back to the default organization.

**Secrets the file names.** Python code entries carry `secret_names`, the names of the secrets
the code may read. Model configs (`extra_headers`, `connection`) and the Python tool connections of
surfaces (`settings`) name secrets with `epicstaff_secret(<name>)` markers. An entity that links a
secret by foreign key carries that secret's name under `<foreign key>_name`
(`LinkedSecretsStrategy`): a config's `api_key_secret_name`, an MCP tool's `auth_secret_name`, a
webhook trigger's `auth_kind` and `auth_secret_name`, a Telegram trigger node's
`telegram_bot_api_key_secret_name`. A file with any name
needs `secrets:USE` on some secret for the importing user
(`403 code_with_secrets_requires_secrets_use_permission`, nothing written), whether the import
would create or reuse the entry. Each name is looked up among the importing organization's live
secrets and used only when the user holds Use on that secret. A name with no secret creates a
placeholder secret when the user has Create, View and Use in the future secret permissions. Every other
name is reported in `missing_secrets`: `not_referenceable` for a secret the user may view but not use,
`not_found` for a hidden one. Code is bound to the secret found, and a created entity is
linked to it; a marker is only text, so it is stored as written. The result's `Secret` entry, shaped like the other entity types, lists
the placeholders created and the existing secrets found; it is absent when there are none, while
`missing_secrets` is always present. The import review answers, per name the import would decide,
what it would do with it (`secret_outcomes`; an entity the import would reuse keeps its own secrets,
so the names of its code and links are left out) and whether it would create placeholders (`creates_missing_secrets`). `secret_names`
lists the file's names for every caller, also one who may not learn the outcomes. The
rules are in [docs/secrets/secret_usage.md](../secrets/secret_usage.md), "Import and export".

**Secret use checks of configs.** `BaseConfigStrategy.create_entity` also runs the strategy's
`secret_use_check`, the same check the API write path runs (`check_llm_config_write` /
`check_embedding_config_write`). A marker for a secret the user may view but not use refuses the import
(`403 entity_permission_denied`, naming it), and one for a hidden secret answers `400` as for a missing one.
It also refuses, with a `400` that rolls the import back, a new
config with a marker or a linked API key when no user imports it, and a plugin credential that sets an endpoint field
of `connection` or names a secret it may not reference.
An OpenAI voice config runs `check_openai_realtime_config_write` the same way: a plugin credential
may not import one with a `base_url`, a person may. Configs the import reuses are never written and
are not checked.

**Model catalog.** An LLM or embedding config's `parameters` and `connection` are fitted to its
model before they are compared or stored (`BaseCatalogConfigStrategy`): settings the model does
not take and connection fields its provider does not declare are dropped, values are kept as they
are, and required connection fields are not demanded. A connection marker must sit in a secret
field (`ConfigValidationService.validate_import`); it may name a secret the importing organization
does not have. When the import creates no placeholder for it, the config shows "needs review".

**"Use Default" across organizations.** An agent definition or a Classification Decision
Table node with `use_default_llm_config` on runs on its organization's current default of its role
(`DefaultModels`), and the organization an import targets may have none. The rules live in one
module, `tables/import_export/default_model_choices.py`, which `tables` registers as an import
pre-transform (`register_import_pre_transform`):

- *Export.* An org-scoped export (every export job, full or partial, and copy-paste) adds
  `source_default_llm_config` to each flagged `AgentDefinition` entry and flagged CDT node entry
  (nested in a `Flow`'s `nodes` or at the top level of a node file): the file id of an `LLMConfig`
  entry holding the default of the entity's role in the entity's own organization at export time.
  That config is exported as a dependency like any own config. Nothing is written when the flag is
  off or the organization has no such default. The hooks are the strategies'
  `extract_org_scoped_dependencies` / `export_entity_org_scoped` (`AgentDefinitionStrategy`,
  `ClassificationDecisionTableNodeStrategy`, and `GraphStrategy` for the nodes of a full flow
  export). The plain `export_entity` / `extract_dependencies_from_instance` never write the key:
  graph version snapshots use them.
- *Import.* `resolve_default_model_choices` runs right after `prepare_import_data` in both import
  services, as a registered import pre-transform, before the transaction and every reuse lookup. For a flagged entry: the target
  organization has a default of the role → the flag stays on; it has none and the key names an
  `LLMConfig` entry of the file → the flag goes off and the entry's own config field
  (`llm_config` / `default_llm_config`) takes that file id, so the config is created (keyless) or
  reused like any imported config; it has none and nothing is carried → the flag stays on and the
  entity runs without a model until the organization sets a default. The key is resolved only
  through the file's own `LLMConfig` ids, never as a database id, and is dropped from every entry
  before the strategies see it. An object or list in the key is a 400 (`_REFERENCE_FIELDS` in
  `preparation.py`). The input bundle is never modified: only the lists and entries that change
  are copied.
- *Pruning.* After resolving, every `LLMConfig` entry a key named is removed when no field of the
  resolved file references it (`_referenced_llm_config_ids`: `AgentDefinition` `llm_config` /
  `fallback_llm_config`, any node's `default_llm_config` / `fallback_llm_config` /
  `prompt_configs[].llm_config`, `DecisionConfig` `llm_config`, `SourceCollection`
  `graph_rags[].llm`). So are the `LLMModel`, `LLMConfigTag` and `LLMModelTag` entries that only
  a removed config (or its removed model) pulled in. An `LLMConfig` entry no key names is never
  removed. A new field an import strategy maps through `EntityType.LLM_CONFIG` must be added to
  `_referenced_llm_config_ids`, or a carried config only it uses is dropped.
- *Permissions.* A carried config needs `llm_configs:CREATE` only when the import actually creates
  it: the target organization has no default of the role, the entity takes the carried config,
  and no matching config of the organization is reused. When the target has a default, the carried
  config is pruned, nothing is created from it, and a caller without that right (a Member) can
  still import or paste the file.
- *Preview.* `InspectService.inspect` (`import/inspect`) resolves the file for the active
  organization the same way (`unused_carried_llm_config_ids`) and does not list a pruned config as
  a review item; the other configs keep their `file_index`.
- The Flow Assistant's model config does not travel in exports at all.

---

## Adding New Entities

An entity lives in the app that owns its model. Adding one takes these steps, in this order:

1. **Add the `EntityType`** (framework):
   - Add a member to `EntityType` in `import_export/enums.py`. Its value is the key of the entity's entries in the export file and never changes once released.
   - Put it in `DEPENDENCY_ORDER` in `import_export/constants.py`, after every type its entries refer to.

2. **Write the serializer** (owner app): a new file in `<owner app>/import_export/serializers/`. Serializers describe the data; creation logic belongs in the strategy. Avoid listing fields; use `__all__` or `exclude` so a new model field is carried automatically.

3. **Write the strategy** (owner app): a new file in `<owner app>/import_export/strategies/`, a subclass of `EntityImportExportStrategy` (`import_export/strategies/base.py`):
   - Set `entity_type` and `serializer_class`.
   - Set `resource_type` to the `ResourceType` whose `CREATE` an import needs to create an entry, the same one the entity's API viewset gates on. It also gates the entity's export and import jobs. Leave it `None` only for an entity created as part of another (a node).
   - Implement `get_instance()`, `extract_dependencies_from_instance()`, `export_entity()` and `create_entity()`. Override `find_existing()` when an existing row can be reused.
   - If the entity is organization-scoped, override `get_org_scope_q()` and stamp `org_id` in `create_entity()` (see [Organization Scoping](#organization-scoping)).
   - Override only the hooks the entity needs; each has a default on the base class:
     | Member | Override when |
     |---|---|
     | `created_resource_type(entry)` | The permission an entry needs depends on its fields (a label's scope) |
     | `archive_member` | Entries carry files that travel next to `export.json` in a zip |
     | `export_option` | The entity is bundled as a dependency only when the caller switches an export option on (`"include_knowledge"`) |
     | `requires_import_job` | A file holding it can be imported only by an import job |
     | `order_entries(entries)` | Entries of this type depend on each other (subflows) |
     | `shape_errors(export_data, stage=...)` | The import must refuse a malformed entry with a 400 before anything is created |
     | `prepare(export_data, organization_id=...)` | Entries must be repaired before the import; return a new dict, never modify the input |
     | `discard_created(created)` | The import creates something outside the database transaction that a failed import must undo |
   - A check or step that is not about one entity type registers through `import_export/hooks.py` instead: `register_import_guard`, `register_import_pre_transform`, `register_import_exclusion`, `register_import_setup`, `register_import_opening_step`, `register_export_post_processor`, `register_export_exclusion`, `register_composite_main_entity`. An inspect preview item registers with `register_review_projector`, and what the review tells about the caller (such as the outcome of the file's secret names) with `register_review_section` (both in `import_export/services/inspect_service.py`).

4. **Register it** from the owner app's `AppConfig.ready()`: `entity_registry.register(MyEntityStrategy())` (with `is_enabled=...` when it follows a feature switch), plus every hook from step 3. Import inside `ready()`, as the existing apps do.

5. **Its own jobs, if it has them**:
   - Export job: add a `TransferJob.MainEntity` choice (`import_export/models.py`, then `make django-makemigrations`), write an `ExportJobDefinition` in `<owner app>/import_export/export_definitions.py` and register it with `register_export_definition(main_entity, definition)` from `ready()`.
   - Import job: register the upload path with `register_import_job_route(path, query_serializer, main_entity, has_sync_import=...)` from `ready()`. The path is routed by `django_app/asgi.py`, not a URLconf, and nginx's template must route it to the raw upload location too.

**Note:** If unsure whether to create a separate entity, ask: "Can this object exist on its own?" If no, it should not be separated. If yes, create a separate strategy.

---

## Adding New Nodes

Nodes are entities owned by `tables`. To add one to import/export:

1. **Add the NodeType**:
   - Add a member to `NodeType` in `tables/node_types.py`.
   - Add the member with the same string value to `EntityType` in `import_export/enums.py`, and to `NODE_ENTITY_TYPES_IN_ORDER` in `import_export/constants.py`. The framework names node types itself so that it needs no flow model.

2. **Add to Dependency Order**:
   - Add the new `EntityType` to `DEPENDENCY_ORDER` in `import_export/constants.py`.

3. **Create a Serializer**:
   - Add a new file in `tables/import_export/serializers/`, following the same pattern as other node serializers.

4. **Create a Strategy**:
   - Add a new file in `tables/import_export/strategies/nodes/`.
   - Define a strategy class inheriting from `EntityImportExportStrategy`.
   - Set `entity_type` to the new `EntityType`.
   - Set `serializer_class` to the new serializer.
   - Implement `get_instance()`, `extract_dependencies_from_instance()`, `export_entity()` and `create_entity()`; they are abstract on the base class.

5. **Register the Node Relation**:
   - Add the new `NodeType` to `NODE_RELATIONS` in `tables/import_export/strategies/nodes/node_maps.py`, mapping it to the reverse-relation accessor name on the `Graph` model.
   - `NODE_TYPE_TO_ENTITY_TYPE` is derived automatically from `NODE_RELATIONS` — no manual update needed.
   - Add the node's list key to `LIST_KEY_TO_ENTITY_TYPE` in `tables/import_export/services/partial_export_service.py`, or the node cannot be copied and pasted (partial export).

6. **Register the Strategy**:
   - Open `tables/apps.py`.
   - Import the new strategy module and register it with `entity_registry.register(MyNodeStrategy())`.

**Note:** For most nodes `create_entity()` only maps the graph id through the `IDMapper` and saves the serializer (see `start_node.py`). A node that depends on other entities tracked by the `IDMapper` (e.g., `subgraph_node`) maps their ids too.

**Note — numbered nodes:** if the new node shows a `#N` badge (its model inherits `NumberedNode`), its strategy's `create_entity()` must pass `node_number=kwargs.get("node_number")` to `serializer.save(...)`. `node_number` is read-only on the serializer, so without this a version restore silently renumbers the node instead of keeping its stored number. See [Node numbers](#node-numbers).

---

## Node numbers

Every numbered node carries `node_number`, its `#N` badge within the graph. The graph's high-water mark is `Graph.node_number_seq`; only `NodeNumberService` (`tables/services/node_number_service.py`) changes it.

- **Export and version snapshots** include each node's `node_number`.
- **Version restore** keeps the stored numbers. A stored number that is missing, invalid, duplicated in the snapshot or still held by a node that survived the wipe is replaced by a fresh number. The counter is never lowered by a restore.
- **Every other import path renumbers.** Full import, import with `replace_existing`, create-from-version and graph copy number the nodes `1..K` in ascending order of their stored numbers. Partial import continues from the target graph's counter, in the same order.
- `GraphStrategy._create_nodes(..., preserve_node_numbers=...)` makes the choice: it always strips `node_number` from the file data and passes it to the node strategy only when preserving, so an import file can never set a node's number.

---

## IDMapper Functionality

The `IDMapper` class tracks all entities created during the import/export process. Its primary functionality is to map the ID of an entity from the export file to the ID of the newly created entity. This ensures that relationships between objects in the original system are accurately recreated in the new system.

---

## Version Conversion

The version conversion system allows import JSON files created with older versions of the export format to be automatically migrated to the current version before processing.

The current supported version is defined by `IMPORT_VERSION` in `import_export/constants.py`. When an import file is read, `VersionConverter.convert()` checks its `"version"` field and applies registered migration functions in order until the data matches `IMPORT_VERSION`. Files without a `"version"` field are treated as version 1.

> **Note:** This mechanism operates exclusively on JSON export files. It does not apply to any other import sources.

### When to add a new converter

After a breaking change to the import/export format (e.g. renamed fields, restructured entities, or removed data), increment `IMPORT_VERSION` and register a converter that transforms data from the previous version.

### How to register a converter

Add a module `import_export/version_conversions/convertions/version_N_to_M.py` with a function decorated with `@VersionConverter.register(from_version=N)`, where `N` is the version the function converts **from**, and import it in that package's `__init__.py`. The function receives the current data dict and must return the updated dict.

The `convertions` package is imported in `ImportExportConfig.ready()` (`import_export/apps.py`), so every decorator-registered function in it is picked up at startup.

A converter describes a past file format, so it never reads today's code: it imports no model and no domain enum, and writes down the field names and node type values it needs as literals (see `version_2_to_3.py`). A field later added to or removed from a model must not change how an old file converts.

---

## FAQ

### What is the Main Entity?

When we mark something as the main entity, it means we skip the step where we check for an existing object during import. In other words, if the main entity is the one being imported, we always create a new instance. The exceptions are the strategies with `reuse_when_main = True` (knowledge collections and custom libraries).

For example, if we import an Agent that already exists in the system and Agent is the main entity, a duplicate will be created. This behavior is intentional: when importing a single top-level entity, it makes sense to create it explicitly, even if a similar object already exists.

---

### How to implement `find_existing()` with deep dependencies?

In our current implementation, we don’t want to go that far. If we truly needed to detect existing objects across multiple levels of dependencies — where each level must match exactly — we should consider generating hashes for those objects and comparing them instead.

However, given the current state of the system, the most reasonable approach is to perform only a shallow, surface-level check rather than attempting deep comparisons.

---
