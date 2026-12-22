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

The `import_export` module is responsible for handling the import and export of various entities within the system. It provides a structured and extensible framework to manage data transfer between the application and external systems or files. The module is designed to ensure consistency, reusability, and ease of adding new entities to the import/export process.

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

1. **Entity Registration**: Each entity that supports import/export has its own strategy implemented in the `import_export/strategies/` directory. Every strategy should be registered in the `tables/apps.py` file to work.
2. **Data Serialization/Deserialization**: During import, data is deserialized using the appropriate serializer. During export, data is serialized into the desired format. Serializers are used almost exclusively for data representation, while object creation logic resides in strategies. Avoid specifying fields directly in serializers; use `__all__` or `exclude` to ensure new fields are automatically handled.
3. **Processing**: The import/export services use the registered strategies to process the data, including validation, transformation, and any entity-specific logic.
4. **Completion**: The processed data is either saved to the database (import) or written to a file or external system (export).

---

## Organization Scoping

Imports run in the caller's **active organization** (resolved at the endpoint and
threaded as `org_id` through `ImportService` into every strategy). Both reuse and
creation are organization-scoped:

- **Reuse (`find_existing`)** is filtered by `strategy.get_org_scope_q(org_id)`:
  - **Strict** resources (Agent, LLM/Embedding/Realtime configs, McpTool, Label)
    match only rows in the active org — `Q(org_id=org_id)`.
  - **Hybrid** resources (provider models, PythonCodeTool) match shared built-in
    rows **or** custom rows in the active org — e.g.
    `Q(is_custom=False) | Q(org_id=org_id)` (models) /
    `Q(built_in=True) | Q(org_id=org_id)` (python tools).
  - **WebhookTrigger** is org-scoped directly — `Q(org_id=org_id)`. `path` is
    globally unique, so `find_existing` tries the exact path first, then the
    `<path>-org<org_id>` rename an earlier import may have created. If another
    org owns the path, `create_entity` stores the trigger under a free variant
    (`<path>-org<org_id>`, then `-2`, `-3`, …) instead of failing; the owning
    org's trigger is never reused or modified.
  - **Tags** are global and never scoped (default `Q()`).
- **Creation (`create_entity`)** stamps the active org, overriding any `org`
  carried in the export file. Org-scoped serializers that have a `(org, name)`
  uniqueness validator must receive the active org in their input data (e.g.
  `data={**data, "org": org_id}`) so the validator checks the target org, not the
  source org. A newly-created **hybrid** row is created as custom + org-owned
  (`is_custom=True` / `built_in=False`) — imports never create global built-ins.
- **Naming** uniqueness (`ensure_unique_identifier`) is checked within the active
  org, except provider models whose `(name, provider)` constraint is global.

Every `get_org_scope_q` returns `Q()` when `org_id is None`, so direct/internal
callers that do not pass an org are unaffected.

**Secret markers.** `BaseConfigStrategy.create_entity` runs the strategy's `secret_use_check`,
the same check the API write path runs (`check_llm_config_write` / `check_embedding_config_write`).
A created config carrying an `epicstaff_secret(<name>)` marker in `extra_headers` or `connection`
needs `secrets:USE` for the importing user, and a plugin credential may not set an endpoint field
of `connection`; a denial is a `400` that rolls the import back. Configs the import reuses are
never written and are not checked.

**Secrets declared by code.** Python code entries carry `secret_names`, the names of the secrets
the code may read. A file with any name needs `secrets:USE` for the importing user
(`403 code_with_secrets_requires_secrets_use_permission`, nothing written). Each name is bound to
the importing organization's live secret of that name; a name with none creates a placeholder
secret when the user has `secrets:CREATE`, and is otherwise reported in `missing_secrets`. The
result's `Secret` entry, shaped like the other entity types, lists the placeholders created and
the existing secrets bound; it is absent when there are none, while `missing_secrets` is always
present. The import review answers, per name the import would bind, what it would do with it
(`secret_outcomes`; a custom tool the import would reuse binds nothing, so its names are left
out) and whether it would create placeholders (`creates_missing_secrets`). The
rules are in [docs/secrets/secret_usage.md](../secrets/secret_usage.md), "Import and export".

**Model catalog.** An LLM or embedding config's `parameters` and `connection` are fitted to its
model before they are compared or stored (`BaseCatalogConfigStrategy`): settings the model does
not take and connection fields its provider does not declare are dropped, values are kept as they
are, and required connection fields are not demanded. A connection marker must sit in a secret
field and name a secret of the importing organization (`ConfigValidationService.validate_import`).

**"Use Default" across organizations.** An agent definition or a Classification Decision
Table node with `use_default_llm_config` on runs on its organization's current default of its role
(`DefaultModels`), and the organization an import targets may have none. The rules live in one
module, `import_export/default_model_choices.py`:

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
  services, before the transaction and every reuse lookup. For a flagged entry: the target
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

To add a new entity to the import/export system, follow these steps:

1. **Create an EntityType**:
   - Add a new record to the `EntityType` enum in `enums.py`.
   - Add the entity to `DEPENDENCY_ORDER` in `constants.py`.

2. **Create a Serializer**:
   - Add a new file in the `serializers` directory (e.g., `my_entity.py`).
   - Define a serializer class for the entity, specifying how the data should be serialized and deserialized.

3. **Create a Strategy**:
   - Add a new file in the `strategies` directory (e.g., `my_entity.py`).
   - Define a strategy class for the entity using `EntityImportExportStrategy`.
   - Set the `entity_type` field to your newly created `EntityType`.
   - Set the `serializer_class` to your newly created serializer.
   - Override `extract_dependencies_from_instance()` if necessary.
   - Override `find_existing()` if logic is needed to find existing entities.
   - Override `create_entity()` to handle all creation logic for the entity.
   - Override `get_org_scope_q()` and stamp `org_id` in `create_entity()` if the entity is organization-scoped (see [Organization Scoping](#organization-scoping)).

4. **Register the Entity**:
   - Open the `tables/apps.py` file.
   - Add an entry for the new entity, linking it to its strategy.

**Note:** If unsure whether to create a separate entity, ask: "Can this object exist on its own?" If no, it should not be separated. If yes, create a separate strategy.

---

## Adding New Nodes

To add a new node to the import/export system, follow these steps:

1. **Create a NodeType**:
   - Add a new record to the `NodeType` enum in `enums.py`.
   - Add the corresponding `EntityType` record to the `EntityType` enum in `enums.py` (node types and entity types share the same string values).

2. **Add to Dependency Order**:
   - Add the new `EntityType` to `DEPENDENCY_ORDER` in `constants.py`.

3. **Create a Serializer**:
   - Add a new file in the `serializers/` directory, following the same pattern as other node serializers.

4. **Create a Strategy**:
   - Add a new file in the `strategies/` directory.
   - Define a strategy class inheriting from `EntityImportExportStrategy`.
   - Set `entity_type` to the new `EntityType`.
   - Set `serializer_class` to the new serializer.
   - Override `create_entity()` if the node has custom import logic.

5. **Register the Node Relation**:
   - Add the new `NodeType` to `NODE_RELATIONS` in `strategies/node_handlers.py`, mapping it to the reverse-relation accessor name on the `Graph` model.
   - `NODE_TYPE_TO_ENTITY_TYPE` is derived automatically from `NODE_RELATIONS` — no manual update needed.

6. **Register the Strategy**:
   - Open `tables/apps.py`.
   - Import the new strategy module and register it with `entity_registry.register(MyNodeStrategy())`.

**Note:** Most nodes do not require a custom `create_entity()` override. Add one only if the node depends on other entities tracked by the `IDMapper` (e.g., `subgraph_node`).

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

The current supported version is defined by `IMPORT_VERSION` in `tables/import_export/constants.py`. When an import file is read, `VersionConverter.convert()` checks its `"version"` field and applies registered migration functions in order until the data matches `IMPORT_VERSION`. Files without a `"version"` field are treated as version 1.

> **Note:** This mechanism operates exclusively on JSON export files. It does not apply to any other import sources.

### When to add a new converter

After a breaking change to the import/export format (e.g. renamed fields, restructured entities, or removed data), increment `IMPORT_VERSION` and register a converter that transforms data from the previous version.

### How to register a converter

Add a function to `tables/import_export/version_conversions/convertions.py` decorated with `@VersionConverter.register(from_version=N)`, where `N` is the version the function converts **from**. The function receives the current data dict and must return the updated dict. *Initial example is already in the that file*. 

The `convertions.py` module is auto-imported in `tables/apps.py`, so any decorator-registered function there is picked up at startup with no additional wiring required.

---

## FAQ

### What is the Main Entity?

When we mark something as the main entity, it means we skip the step where we check for an existing object during import. In other words, if the main entity is the one being imported, we always create a new instance.

For example, if we import an Agent that already exists in the system and Agent is the main entity, a duplicate will be created. This behavior is intentional: when importing a single top-level entity, it makes sense to create it explicitly, even if a similar object already exists.

---

### How to implement `find_existing()` with deep dependencies?

In our current implementation, we don’t want to go that far. If we truly needed to detect existing objects across multiple levels of dependencies — where each level must match exactly — we should consider generating hashes for those objects and comparing them instead.

However, given the current state of the system, the most reasonable approach is to perform only a shallow, surface-level check rather than attempting deep comparisons.

---
