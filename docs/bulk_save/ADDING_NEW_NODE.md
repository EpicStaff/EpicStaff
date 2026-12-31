# Adding a New Node Type to the Bulk Save Service

This document describes every file you need to touch (and which ones you do **not** need to touch) when registering a new node type with the bulk save flow.

---

## Architecture Summary

The bulk save system is driven by `NODE_TYPE_REGISTRY` — a list of `NodeTypeConfig` entries in `registry.py`. Most of the machinery reads from this registry at runtime, so adding a new node type requires only a minimal set of changes.

```
NODE_TYPE_REGISTRY
    ↓ drives
GraphBulkSaveInputSerializer   — auto-injects list fields
DeletedEntitiesSerializer      — auto-injects delete id fields
GraphBulkSaveService (Pass 1)  — iterates configs for validation
GraphBulkSaveService (Pass 2)  — iterates configs for deletions
_collect_payload_temp_ids      — iterates configs for temp_id scan
```

Edges (`edge_list`) are **not** in the registry. They have their own validation path in the service. This guide only covers regular node types.

---

## Case 1 — Standard Node (no nested write logic)

Most nodes fall into this category: a flat or shallow serializer, no custom save behaviour needed.

### Step 1 — Add a bulk serializer

File: `tables/serializers/graph_bulk_save_serializers.py`

```python
from tables.serializers.model_serializers import YourNewNodeSerializer


class YourNewNodeBulkSerializer(BulkSaveNodeMixin, YourNewNodeSerializer):
    pass
```

`BulkSaveNodeMixin` injects the optional `id` and `uuid` fields and the wire-only `temp_id` and `node_number_hint` fields automatically. No other changes to this class are needed. (Its base, `BulkSaveEntityMixin`, has no `uuid` and is used directly only by edges.)

### Step 2 — Register the node type

File: `tables/services/graph_bulk_save_service/registry.py`

Add an import at the top:

```python
from tables.models.graph_models import YourNewNode
```

Add an import for the serializer:

```python
from tables.serializers.graph_bulk_save_serializers import YourNewNodeBulkSerializer
```

Add one entry to `NODE_TYPE_REGISTRY`:

```python
NODE_TYPE_REGISTRY: list[NodeTypeConfig] = [
    # ... existing entries ...
    NodeTypeConfig(
        "your_new_node_list",  # list_key  — key in the request payload
        "your_new_node_ids",  # delete_key — key in deleted{}
        YourNewNode,  # model_class
        YourNewNodeBulkSerializer,  # serializer_class
    ),
]
```

No `saveable_factory` argument is needed; the default factory (`DefaultNodeSaveableFactory`) is used automatically. Two other arguments guard permissions:

- `starts_runs=True` — required for a trigger node (it starts flow runs by itself); writing one then needs `FLOWS.USE`.
- `secret_use_check=check_<entity>_write` — required for a node that references secrets; the check lives in `tables/services/secrets/secret_use_checks.py`.

**Scope every reference to the organization.** In `YourNewNodeSerializer`, declare `graph` and every other writable foreign key or many-to-many field explicitly: `OrgScopedPrimaryKeyRelatedField` (`rbac/scoping/fields.py`), `OrgVisiblePrimaryKeyRelatedField` for resources with shared built-ins, or `KeptLinkPrimaryKeyRelatedField` (`tables/serializers/utils/soft_delete_fields.py`) for a secret. The field that `ModelSerializer` generates by itself accepts ids of other organizations. Add a test that another organization's id is refused like a missing one.

### Step 3 — Add the list to the graph response

File: `tables/views/model_view_sets.py`, method `GraphViewSet.get_queryset()`

The refreshed graph returned after a save comes from `GraphSerializer` (`tables/serializers/model_serializers/graph_serializers.py`). Declare the new list there (`your_new_node_list = YourNewNodeSerializer(many=True, read_only=True)`) and add its name to `Meta.fields`. Then add a `Prefetch` so it is loaded without a query per flow:

```python
(Prefetch("your_new_node_list", queryset=YourNewNode.objects.all()),)
```

The `related_name` on the `graph` FK of your model must match the first argument — by convention `{snake_case_model_name}_list`.

### Step 4 — Update the Swagger schema

File: `tables/swagger_schemas/knowledge_schemas/graph_bulk_save_schemas.py`

Add the new list key to the `SaveFlowRequest` fields:

```python
"your_new_node_list": drf_serializers.ListField(
    child=drf_serializers.DictField(), required=False
),
```

Add the new delete key to the `DeletedIds` fields:

```python
"your_new_node_ids": _id_list_field,
```

---

### What updates automatically (no changes needed)

| Component | Why |
|---|---|
| `GraphBulkSaveInputSerializer` | `get_fields()` injects a list field for every `config.list_key` in the registry |
| `DeletedEntitiesSerializer` | `get_fields()` injects a delete-id field for every `config.delete_key` in the registry |
| Service Pass 1 validation loop | Iterates `NODE_TYPE_REGISTRY`; new config is picked up automatically |
| Service deletion loop | Same — new config's `delete_key` is handled without code changes |
| `_collect_payload_temp_ids` | Scans every `config.list_key` in the registry for `temp_id` values |

---

## Case 2 — Node with Nested Write Logic

Use this when your node has related objects that must be created/replaced as part of the same save (like `DecisionTableNode` with `ConditionGroup` / `Condition`).

### Step 1 — Same as Case 1

Create `YourNewNodeBulkSerializer` in `graph_bulk_save_serializers.py`.

### Step 2 — Create a custom Saveable

File: `tables/services/graph_bulk_save_service/saveables.py`

```python
class YourNewNodeSaveable(_SerializerSaveable):
    """
    Wraps a validated YourNewNodeBulkSerializer and any extra nested data.

    Defers the actual save so it executes inside the atomic write phase.
    """

    def __init__(self, serializer, nested_data, instance=None):
        super().__init__(serializer)
        self._nested_data = nested_data
        self._instance = instance

    def save(self):
        node = super().save()

        # Replace nested relations (delete old, bulk-create new).
        if self._instance is not None:
            RelatedModel.objects.filter(your_new_node=node).delete()

        if self._nested_data:
            # bulk-create the nested objects here
            pass

        return node
```

Always subclass `_SerializerSaveable` and write the node row through `super().save()`: it strips wire-only fields (e.g. `temp_id`) before the ORM write and stores the node number the service assigned.

### Step 3 — Create a custom SaveableFactory

File: `tables/services/graph_bulk_save_service/factories/your_new_node.py`

```python
from tables.services.graph_bulk_save_service.factories.base import NodeSaveableFactory
from tables.services.graph_bulk_save_service.saveables import YourNewNodeSaveable


class YourNewNodeSaveableFactory(NodeSaveableFactory):
    def preprocess_data(self, data: dict, payload_temp_ids: set) -> tuple[dict, dict]:
        # Pop nested fields the serializer must not see.
        nested = data.pop("your_nested_field", None)
        return data, {"your_nested_field": nested}

    def build(self, serializer, extra: dict, instance=None):
        return YourNewNodeSaveable(serializer, extra.get("your_nested_field"), instance)
```

Problems found in `preprocess_data` go into `extra["preprocess_errors"]` (a list); the service reads no other key for errors.

Re-export from `tables/services/graph_bulk_save_service/factories/__init__.py`:

```python
from .your_new_node import YourNewNodeSaveableFactory
```

Create a singleton in `registry.py` (factories are stateless):

```python
_YOUR_NEW_FACTORY = YourNewNodeSaveableFactory()
```

### Step 4 — Register with the custom factory

```python
(
    NodeTypeConfig(
        "your_new_node_list",
        "your_new_node_ids",
        YourNewNode,
        YourNewNodeBulkSerializer,
        saveable_factory=_YOUR_NEW_FACTORY,
    ),
)
```

### Steps 5 & 6 — Graph response + Swagger

Same as Case 1 Steps 3 and 4.

---

## Checklist

### Standard node

- [ ] `graph_bulk_save_serializers.py` — add `XxxNodeBulkSerializer(BulkSaveNodeMixin, XxxNodeSerializer)`
- [ ] `XxxNodeSerializer` — every writable relation uses an org-scoped field, with a cross-org test
- [ ] `registry.py` — add `NodeTypeConfig` entry to `NODE_TYPE_REGISTRY`; set `starts_runs` for a trigger node and `secret_use_check` for a node that references secrets
- [ ] `graph_serializers.py` — add the `xxx_list` field to `GraphSerializer` and its `Meta.fields`
- [ ] `model_view_sets.py` — add `Prefetch("xxx_list", ...)` in `GraphViewSet.get_queryset()`
- [ ] `graph_bulk_save_schemas.py` — add list key to the `SaveFlowRequest` fields and delete key to the `DeletedIds` fields

### Node with nested write logic (in addition to the above)

- [ ] `saveables.py` — add `XxxNodeSaveable` class
- [ ] `factories/xxx_node.py` — add `XxxNodeSaveableFactory` class
- [ ] `factories/__init__.py` — re-export the new factory
- [ ] `registry.py` — add factory singleton, pass to `NodeTypeConfig`

---

## Example: adding a hypothetical `CommentNode`

**`graph_bulk_save_serializers.py`**
```python
class CommentNodeBulkSerializer(BulkSaveNodeMixin, CommentNodeSerializer):
    pass
```

**`registry.py`** (import + registry entry)
```python
from tables.models.graph_models import CommentNode
from tables.serializers.graph_bulk_save_serializers import CommentNodeBulkSerializer

# Inside NODE_TYPE_REGISTRY:
(
    NodeTypeConfig(
        "comment_node_list",
        "comment_node_ids",
        CommentNode,
        CommentNodeBulkSerializer,
    ),
)
```

**`graph_serializers.py`** (in `GraphSerializer`; also add the name to `Meta.fields`)
```python
comment_node_list = CommentNodeSerializer(many=True, read_only=True)
```

**`model_view_sets.py`** (inside `get_queryset` prefetch list)
```python
(Prefetch("comment_node_list", queryset=CommentNode.objects.all()),)
```

**`graph_bulk_save_schemas.py`**
```python
# In the SaveFlowRequest fields:
"comment_node_list": drf_serializers.ListField(
    child=drf_serializers.DictField(), required=False
),

# In the DeletedIds fields:
"comment_node_ids": _id_list_field,
```

After these five changes bulk save fully supports the new node type: it can be created, updated, and deleted through the bulk save endpoint, and its errors come back in the standard error envelope alongside all other node types. Each error item's `attr` is the list key from `NODE_TYPE_REGISTRY`, the item's position in the submitted list and the field path, such as `comment_node_list.2.name`; nothing node-specific is needed for that.

---

## Key Files Reference

| File | Role |
|---|---|
| `tables/serializers/graph_bulk_save_serializers.py` | Bulk serializer definitions; `BulkSaveNodeMixin` adds `id`, `uuid`, `temp_id` and `node_number_hint` |
| `tables/serializers/model_serializers/graph_serializers.py` | `GraphSerializer` — the read response after save |
| `tables/services/graph_bulk_save_service/registry.py` | `NODE_TYPE_REGISTRY`, `NodeTypeConfig`, factory singletons |
| `tables/services/graph_bulk_save_service/factories/base.py` | `NodeSaveableFactory` ABC, `DefaultNodeSaveableFactory` |
| `tables/services/graph_bulk_save_service/factories/decision_table.py` | `DecisionTableNodeSaveableFactory`, an example of a factory with nested rows and routing refs |
| `tables/services/graph_bulk_save_service/saveables.py` | `_SerializerSaveable`, one saveable per node type with nested rows or routing (`DecisionTableNodeSaveable`, …), `_NodeSaveable`, `_EdgeSaveable` |
| `tables/services/graph_bulk_save_service/service.py` | `GraphBulkSaveService` — two-pass validation and atomic write orchestration |
| `tables/views/model_view_sets.py` | `GraphViewSet.get_queryset()` — prefetch for the read response after save |
| `tables/swagger_schemas/knowledge_schemas/graph_bulk_save_schemas.py` | Swagger schema for the `POST /api/graphs/{pk}/save/` endpoint |
