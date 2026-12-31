# Copy System Documentation

## Comprehensive Technical Documentation for Developers

This document covers the architecture and workflows of the copy system, and explains how to extend it with new entities or graph node types.

---

## Table of Contents

1. [System Overview](#system-overview)
2. [Key Components](#key-components)
3. [How It Works](#how-it-works)
4. [Copyable Entities](#copyable-entities)
5. [Adding a New Top-Level Entity](#adding-a-new-top-level-entity)
6. [Adding a New Node to Graph Copy](#adding-a-new-node-to-graph-copy)
7. [Helpers Reference](#helpers-reference)

---

## System Overview

The copy system duplicates entities within the application. Each copyable entity has its own dedicated service class under `src/django_app/tables/services/copy_services/`, except the tool ones, which are in `src/django_app/tools/services/copy_services/`, and the agent one, which is `src/django_app/agents/services/agent_definition_copy_service.py`. All copy operations are triggered through a `copy` action on the entity's ViewSet and are wrapped in `transaction.atomic()` — a failed copy leaves no partial data in the database.

---

## Key Components

| Component | Purpose |
|---|---|
| `BaseCopyService` | Abstract base class defining the `copy(entity, name=None, org_id=None, user=None)` interface for all copy services |
| Copy service classes | Entity-specific logic for duplicating each model and its relationships (inherit `BaseCopyService`) |
| `CopyActionMixin` | ViewSet mixin that provides the standard `copy` action, configured via `copy_service_class` and `copy_serializer_class`. Override its `check_copy_allowed(request, instance)` hook to refuse a copy that needs more permissions |
| `NODE_COPY_HANDLERS` | Registry mapping each `NodeType` to a handler function used during graph copy |
| `helpers.py` | Shared utilities: `next_copy_name`, `copy_python_code`, `get_base_node_fields` |
| `next_copy_name` | Picks a free name for the copy in the organization, under a lock, so two copies running at once cannot pick the same name |
| `ensure_unique_identifier` | Used by `next_copy_name`: generates a unique name by appending ` #2`, ` #3`, … when a name conflict exists |

---

## How It Works

1. **Request**: A `POST /api/{entity}/{id}/copy/` request is received with an optional `name` field in the body.
2. **Transaction**: The ViewSet action calls `check_copy_allowed`, then opens `transaction.atomic()`.
3. **Service call**: The appropriate copy service is instantiated and its `copy(instance, name=..., user=..., org_id=...)` method is called with the caller and the active organization.
4. **Name resolution**: `next_copy_name` checks existing names and appends a numeric suffix if needed.
5. **Entity creation**: A new model instance is created with all scalar fields copied from the original.
6. **Relationship handling**: Relationships are either re-linked (shared references) or fully duplicated depending on the entity — see [Copyable Entities](#copyable-entities).
7. **Post-processing** (graphs only): Internal node ID references are remapped using `node_id_map`.
8. **Response**: The newly created entity is serialized and returned as **201 CREATED**.

---

## Copyable Entities

### Agent — `AgentDefinitionCopyService`

- The agent's settings and realtime settings are duplicated.
- LLM configs, labels, shared surfaces, tools and the realtime provider config are **re-linked** to the same objects, not cloned.
- Surfaces the agent owns are **cloned**, which needs the Create permission on surfaces. A default surface that points at an owned surface points at its clone in the copy.
- The copy stays in the agent's organization.

### Graph — `GraphCopyService`

- All scalar fields are duplicated.
- Every node is cloned via `NODE_COPY_HANDLERS` (see below). A `node_id_map` (`old_id → new_id`) is built during this step.
- `Edge` records are cloned with `start_node_id`/`end_node_id` remapped through `node_id_map`.
- Nodes get new node numbers from 1, in the order of the original ones. Schedule triggers are copied inactive.
- Copying a flow with trigger nodes needs the Use permission on flows. Copying a flow whose code declares secrets needs the Use permission on secrets.
- After all nodes and edges are created, three post-processing passes remap any remaining node ID references:
  - `_remap_decision_table_references` — fixes `default_next_node_id`, `next_error_node_id`, and per-group `next_node_id` on `DecisionTableNode`.
  - `_remap_classification_decision_table_references` — the same for `ClassificationDecisionTableNode`.
  - `_remap_human_approval_routes` — fixes the route targets of `HumanApprovalNode`.

### PythonCodeTool — `PythonCodeToolCopyService`

- A **new** `PythonCode` object is always created (not shared).
- `variables` are duplicated and labels are re-linked.
- A copy of a built-in tool is a custom tool. If the built-in tool has libraries, the copy gets its own venv with them, which needs the Create permission on venvs.
- Copying a tool whose code declares secrets needs the Use permission on secrets.

### McpTool — `McpToolCopyService`

- All scalar fields are duplicated. The `auth_secret` and labels are re-linked.

### AuditFilterPreset — `AuditFilterPresetCopyService`

- The copy belongs to the caller. It is shared only when the request sends `is_shared: true`.
- The viewset has its own `copy` action, without `CopyActionMixin`, and name conflicts get ` (2)`, ` (3)`, ….

---

## Adding a New Top-Level Entity

1. **Create a service** in `src/django_app/tables/services/copy_services/`, inheriting from `BaseCopyService`:

   ```python
   # my_entity_copy_service.py
   from django.db import transaction
   from rbac.authorship import record_last_edit, resolve_author
   from tables.models import MyEntity
   from tables.services.copy_services.base_copy_service import BaseCopyService
   from tables.services.copy_services.helpers import next_copy_name


   class MyEntityCopyService(BaseCopyService):
       """Copy service for MyEntity."""

       def copy(
           self,
           entity: MyEntity,
           name: str | None = None,
           org_id: int | None = None,
           user=None,
       ) -> MyEntity:
           target_org_id = org_id if org_id is not None else entity.org_id
           with transaction.atomic():
               new_entity = MyEntity.objects.create(
                   name=next_copy_name(
                       MyEntity, org_id=target_org_id, base_name=name or entity.name
                   ),
                   org_id=target_org_id,
                   created_by=resolve_author(user),
                   # copy other fields here
               )
               record_last_edit(new_entity, user)
           return new_entity
   ```

2. **Add `CopyActionMixin` to the ViewSet** in `model_view_sets.py`, and map the `copy` action to a permission:

   ```python
   class MyEntityViewSet(OrgScopedViewSetMixin, CopyActionMixin, ModelViewSet):
       permission_classes = [IsAuthenticated, HasOrgPermission]
       rbac_resource_type = ResourceType.MY_ENTITIES
       rbac_action_map = {**DEFAULT_ACTION_MAP, "copy": Permission.CREATE}
       copy_service_class = MyEntityCopyService
       copy_serializer_class = MyEntitySerializer
       # No need to write a copy method — CopyActionMixin provides it.
   ```

---

## Adding a New Node to Graph Copy

The graph copy service dispatches node creation through `NODE_COPY_HANDLERS` — a dictionary in `node_copy_handlers.py` that maps each `NodeType` to a `(relation_name, handler_function)` tuple.

### Steps

1. **Write a handler function** in `node_copy_handlers.py`:

   ```python
   def copy_my_new_node(
       graph: Graph, node: MyNewNode, user, node_number: int | None, actor: SecretActor | None
   ) -> MyNewNode:
       return MyNewNode.objects.create(
           graph=graph,
           node_number=node_number,
           created_by=resolve_author(user),
           **get_base_node_fields(node),  # copies input_map, node_name, output_variable_path, metadata
           my_extra_field=node.my_extra_field,
       )
   ```

   - If the node owns a `PythonCode` object, duplicate it with `copy_python_code(node.python_code, actor=actor)`.
   - If the node has nested child objects (like `TelegramTriggerNodeField`), iterate and clone them inside the handler.
   - If the node holds a **reference** to another entity (like `SubGraphNode → subgraph`), pass the same FK — do not clone the referenced entity.

2. **Register the handler** in `NODE_COPY_HANDLERS`:

   ```python
   NODE_COPY_HANDLERS: dict[NodeType, tuple[str, Callable]] = {
       # ... existing entries ...
       NodeType.MY_NEW_NODE: ("my_new_node_list", copy_my_new_node),
   }
   ```

   - `NodeType.MY_NEW_NODE` must exist in the `NodeType` enum (`tables/node_types.py`), and its value also in `import_export.enums.EntityType` and `import_export.constants.NODE_ENTITY_TYPES_IN_ORDER`.
   - `"my_new_node_list"` is the reverse accessor name on the `Graph` model (the `related_name` of the FK on `MyNewNode`).

3. **Check for post-processing needs**: If the new node stores references to other node IDs (like `DecisionTableNode` does), add remapping logic in `GraphCopyService._remap_decision_table_references` or create a dedicated `_remap_*` method and call it at the end of `GraphCopyService.copy()`.

That's all. The `GraphCopyService` loop picks up the new handler automatically — no changes to `graph_copy_service.py` are needed unless post-processing is required.

---

## Helpers Reference

### `copy_python_code(python_code: PythonCode, *, actor: SecretActor | None) -> PythonCode`

Creates and returns a new `PythonCode` instance with all fields duplicated (`code`, `entrypoint`, `venv_id`, `global_kwargs`, `execution_timeout`) and the same declared secrets. When the code declares secrets and `actor` lacks the Use permission on secrets, it raises `CodeWithSecretsRequiresSecretsUsePermissionError`. Use this whenever a node or tool owns a `PythonCode` object to avoid shared mutable state between the original and the copy.

### `get_base_node_fields(node) -> dict`

Returns a dictionary of the shared `BaseNode` fields: `input_map`, `node_name`, `output_variable_path`, `metadata`. Pass `**get_base_node_fields(node)` when creating most node types to avoid repeating the same four field assignments in every handler.
