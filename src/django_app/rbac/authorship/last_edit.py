import datetime
import json
from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from django.contrib.contenttypes.models import ContentType
from django.db import models
from django.utils import timezone
from loguru import logger
from rest_framework import serializers
from src.shared.models import UserAction
from user_audit.context import current_context
from user_audit.recorder import describe_for_record, record_user_action
from user_audit.targets import TARGET_NAME_FIELDS, TargetDescription

from rbac.authorship.policy import resolve_author
from rbac.models.last_edit import LastEditTrackedModel, ResourceLastEdit

LAST_EDIT_TRACKER_CONTEXT_KEY = "last_edit_tracker"
# Set in a serializer context to render without authorship: `created_by` stays its
# plain id and `last_edited_by`/`last_edited_at` are left out, so rendering reads no
# user and no last edit. Propagates to nested serializers. Used for change-detection
# state and for payloads no person reads (surface combining, internal service lookups).
RENDER_FOR_NO_PERSON_CONTEXT_KEY = "omit_authorship"

# Keys a write changes without the resource's own state changing: timestamps,
# authorship, the optimistic-lock hash and the graph save counter.
VOLATILE_REPRESENTATION_KEYS = frozenset(
    {
        "updated_at",
        "content_hash",
        "last_edited_by",
        "last_edited_at",
        "created_by",
        "created_at",
        "save_version",
    }
)
_CHILD_ROW_ID_KEY = "id"

# (owner model, owner primary key) of the resource an edit of a row also edits.
OwnerReference = tuple[type[models.Model], Any]


def record_last_edit(
    instance: LastEditTrackedModel,
    user: object | None,
    *,
    edited_at: datetime.datetime | None = None,
) -> None:
    """Record `user` as the last editor of `instance` at `edited_at` (default: now)."""
    record_last_edits([instance], user, edited_at=edited_at)


def record_last_edits(
    instances: Iterable[LastEditTrackedModel],
    user: object | None,
    *,
    edited_at: datetime.datetime | None = None,
) -> None:
    """Upsert the last edit of every instance in one statement.

    Does nothing when `user` is None (no acting user). A user that does not resolve to an
    author, such as the system API-key principal, is recorded as a NULL editor; rows that
    opt out via `records_last_edit()` are skipped. Never sets `created_by`: an edit does
    not make the editor the author. Records no user action: a direct caller (copy, import,
    restore) is described by the request's own user-action record.
    """
    if user is None:
        return
    editor = resolve_author(user)
    edited_at = edited_at or timezone.now()
    _upsert(
        RecordedLastEdit(instance, editor.pk if editor else None, edited_at)
        for instance in instances
    )


@dataclass(frozen=True)
class RecordedLastEdit:
    """A last edit to write exactly as recorded earlier, e.g. in a graph version."""

    resource: LastEditTrackedModel
    edited_by_id: int | None
    edited_at: datetime.datetime


def restore_last_edits(recorded: Iterable[RecordedLastEdit]) -> None:
    """Upsert each resource's recorded editor and time in one statement.

    The caller decides whether a recorded editor may still be shown. Rows that opt out
    via `records_last_edit()` are skipped.
    """
    _upsert(recorded)


def _upsert(recorded: Iterable[RecordedLastEdit]) -> None:
    rows: dict[tuple[int, Any], ResourceLastEdit] = {}
    for entry in recorded:
        if not entry.resource.records_last_edit():
            continue
        content_type = ContentType.objects.get_for_model(entry.resource)
        rows[(content_type.pk, entry.resource.pk)] = ResourceLastEdit(
            content_type=content_type,
            object_id=entry.resource.pk,
            edited_by_id=entry.edited_by_id,
            edited_at=entry.edited_at,
        )
    if not rows:
        return
    ResourceLastEdit.objects.bulk_create(
        rows.values(),
        update_conflicts=True,
        unique_fields=["content_type", "object_id"],
        update_fields=["edited_by", "edited_at"],
    )


@dataclass
class _WatchedWrite:
    instance: models.Model
    state_serializer: serializers.BaseSerializer | None = None
    state_before: dict | None = None
    owner_before: OwnerReference | None = None
    name_before: str | None = None


@dataclass(frozen=True)
class _EditAction:
    action: UserAction
    target: models.Model
    previous_name: str | None = None
    # Read before a deletion, while the row still has its primary key.
    target_description: TargetDescription | None = None


class LastEditTracker:
    """Find the resources a set of writes really changed and record their last edit.

    A write that nests child rows outside `serializer.update()` passes one tracker in the
    serializer context under `LAST_EDIT_TRACKER_CONTEXT_KEY` and calls `finish()` after
    its last write. Models declare `last_edit_owner_field` (the FK to the resource their
    edits also edit), `last_edit_canvas_fields` (canvas field -> keys that edit the
    owner; never an edit of the row itself) and, optionally, `last_edit_state_prefetch()`
    (the relations a render of a row reads, prefetched once for all rows in `finish()`).

    `finish()` also records a user action per named row (see `TARGET_NAME_FIELDS`) that
    really changed: `created`, `updated`, `renamed` when its name changed, or `deleted`. An
    owner is recorded once as `updated` when it was edited on its rows' canvas fields (a
    moved node) or through an unnamed row (an edge), unless one of its named rows was
    recorded. Rows passed to `mark_edited` record nothing here.
    """

    def __init__(self, user: object):
        self._user = user
        self._watched: dict[tuple[type[models.Model], Any], _WatchedWrite] = {}
        self._edited_owner_references: set[OwnerReference] = set()
        self._marked_edited: list[LastEditTrackedModel] = []
        self._deletions: list[_EditAction] = []
        # A tracked write records its own user actions, so the request's fallback
        # record must not describe it again, even when nothing changed.
        context = current_context()
        if context is not None:
            context.recorded = True

    def watch_update(self, serializer: serializers.BaseSerializer, instance: models.Model) -> None:
        """Remember the state of `instance` before its first write in this tracker."""
        key = _identity(instance)
        if key not in self._watched:
            state_serializer = state_serializer_for(serializer)
            self._watched[key] = _WatchedWrite(
                instance,
                state_serializer,
                comparable_state(state_serializer, instance),
                _owner_reference(instance),
                _name(instance),
            )

    def watch_create(self, serializer: serializers.BaseSerializer, instance: models.Model) -> None:
        """Remember that `instance` was created; a creation edits it and its owner."""
        self._watched.setdefault(_identity(instance), _WatchedWrite(instance))

    def watch_delete(self, instance: models.Model) -> None:
        """Remember that `instance` is being deleted; a deletion edits its owner.

        Call it before the delete: `instance` is described now, while it has its primary key.
        Only for a delete that removes the row at once, recorded as `deleted`: a row the
        delete moves to the recycle bin is recorded by DeleteService, so watching it too
        would record it twice.
        """
        self._add_owner_reference(_owner_reference(instance))
        target_description = describe_for_record(instance)
        if target_description is not None:
            self._deletions.append(
                _EditAction(UserAction.DELETED, instance, target_description=target_description)
            )

    def mark_edited(self, resource: LastEditTrackedModel) -> None:
        """Record `resource` as edited by a write this tracker did not watch."""
        self._marked_edited.append(resource)

    def finish(self) -> None:
        """Compare every watched update with its current state and record the edited resources.

        Edited rows, the owners they edited and the rows marked edited are recorded in one
        statement.
        """
        edited = []
        actions = []
        # Owners edited by an update of one of their rows, a candidate owner record.
        owners_edited_by_updates: set[OwnerReference] = set()
        _reload_persisted_states(
            [
                watched.instance
                for watched in self._watched.values()
                if watched.state_serializer is not None
            ]
        )
        for watched in self._watched.values():
            if watched.state_serializer is None:
                edited.append(watched.instance)
                self._add_owner_reference(_owner_reference(watched.instance))
                actions.append(_EditAction(UserAction.CREATED, watched.instance))
                continue
            state_after = comparable_state(watched.state_serializer, watched.instance)
            canvas_fields = getattr(watched.instance, "last_edit_canvas_fields", {})
            if _owner_view(state_after, canvas_fields) != _owner_view(
                watched.state_before, canvas_fields
            ):
                for reference in (watched.owner_before, _owner_reference(watched.instance)):
                    self._add_owner_reference(reference)
                    if reference is not None:
                        owners_edited_by_updates.add(reference)
            if _without(state_after, canvas_fields) != _without(
                watched.state_before, canvas_fields
            ):
                edited.append(watched.instance)
                actions.append(_update_action(watched))
        actions.extend(self._deletions)
        edited.extend(self._marked_edited)
        edited.extend(_load_owners(self._edited_owner_references, known=edited))
        self._watched.clear()
        self._edited_owner_references.clear()
        self._marked_edited.clear()
        self._deletions.clear()
        record_last_edits(
            [instance for instance in edited if isinstance(instance, LastEditTrackedModel)],
            self._user,
        )
        if self._user is not None:
            _record_user_actions(
                _with_owner_records(actions, owners_edited_by_updates, edited), edited
            )

    def _add_owner_reference(self, reference: OwnerReference | None) -> None:
        if reference is not None:
            self._edited_owner_references.add(reference)


def _update_action(watched: _WatchedWrite) -> _EditAction:
    name_after = _name(watched.instance)
    if name_after != watched.name_before:
        return _EditAction(UserAction.RENAMED, watched.instance, watched.name_before)
    return _EditAction(UserAction.UPDATED, watched.instance)


def _with_owner_records(
    actions: list[_EditAction],
    owners_edited_by_updates: set[OwnerReference],
    edited: list[models.Model],
) -> list[_EditAction]:
    # An unnamed row (an edge, a table entry) would read as "updated edge" with nothing
    # to tell it apart, so its change is recorded on its owner instead.
    named_actions = []
    candidate_owners = set(owners_edited_by_updates)
    for action in actions:
        owner_reference = _owner_reference(action.target)
        if _name_field(action.target) is None and owner_reference is not None:
            candidate_owners.add(owner_reference)
        else:
            named_actions.append(action)
    recorded = {_identity(action.target) for action in named_actions} | {
        _owner_reference(action.target) for action in named_actions
    }
    edited_by_identity = {_identity(instance): instance for instance in edited}
    return named_actions + [
        _EditAction(UserAction.UPDATED, edited_by_identity[reference])
        for reference in candidate_owners - recorded
        if reference in edited_by_identity
    ]


def _record_user_actions(actions: list[_EditAction], edited: list[models.Model]) -> None:
    """Record each action in its resource's org, or else its owner's, naming the owner as parent.

    Every owner is among `edited`: `finish()` loads the owner of each row it records.
    """
    try:
        edited_by_identity = {_identity(instance): instance for instance in edited}
        for action in actions:
            owner = edited_by_identity.get(_owner_reference(action.target))
            org_id = getattr(action.target, "org_id", None) or getattr(owner, "org_id", None)
            if org_id is None:
                continue
            record_user_action(
                action=action.action,
                org_id=org_id,
                target=action.target,
                target_description=action.target_description,
                previous_name=action.previous_name,
                parent=owner,
            )
    except Exception:
        logger.exception("Failed to record user actions for {} edited resource(s)", len(actions))


def _name_field(instance: models.Model) -> str | None:
    return next((field for field in TARGET_NAME_FIELDS if hasattr(instance, field)), None)


def _name(instance: models.Model) -> str | None:
    name_field = _name_field(instance)
    return getattr(instance, name_field) if name_field is not None else None


def affects_last_edits(instance: models.Model) -> bool:
    """Return whether a write of `instance` can record a last edit, for itself or its owner."""
    return isinstance(instance, LastEditTrackedModel) or _owner_reference(instance) is not None


def _owner_reference(instance: models.Model) -> OwnerReference | None:
    owner_field_name = getattr(instance, "last_edit_owner_field", None)
    if owner_field_name is None:
        return None
    owner_field = instance._meta.get_field(owner_field_name)
    owner_id = getattr(instance, owner_field.attname)
    if owner_id is None:
        return None
    return owner_field.related_model._meta.concrete_model, owner_id


def _load_owners(
    references: set[OwnerReference], *, known: list[models.Model]
) -> list[models.Model]:
    known_identities = {_identity(instance) for instance in known}
    ids_by_model: dict[type[models.Model], set[Any]] = defaultdict(set)
    for model, owner_id in references - known_identities:
        ids_by_model[model].add(owner_id)
    return [
        owner
        for model, owner_ids in ids_by_model.items()
        for owner in model._base_manager.in_bulk(owner_ids).values()
    ]


def _identity(instance: models.Model) -> tuple[type[models.Model], Any]:
    return instance._meta.concrete_model, instance.pk


def reload_persisted_state(instance: models.Model) -> None:
    """Re-read `instance` and drop its cached relations, so it renders what is stored.

    Writes made after the instance was loaded (QuerySet.update(), child rows) are not in
    memory; a comparison of states (`comparable_state`) must read the persisted state.
    """
    instance.refresh_from_db()
    if hasattr(instance, "_prefetched_objects_cache"):
        instance._prefetched_objects_cache = {}
    instance._state.fields_cache = {}


def _reload_persisted_states(instances: list[models.Model]) -> None:
    """`reload_persisted_state` of each row, then the relations its render reads, once for all rows of a model.

    A model names those relations with a `last_edit_state_prefetch()` class method; each
    costs one query for every row of the model, rather than one per row.
    """
    rows_by_model: dict[type[models.Model], list[models.Model]] = defaultdict(list)
    for instance in instances:
        reload_persisted_state(instance)
        rows_by_model[type(instance)].append(instance)
    for model, rows in rows_by_model.items():
        state_prefetch = getattr(model, "last_edit_state_prefetch", None)
        lookups = state_prefetch() if state_prefetch is not None else []
        if lookups:
            models.prefetch_related_objects(rows, *lookups)


def state_serializer_for(serializer: serializers.BaseSerializer) -> serializers.BaseSerializer:
    """Return the serializer whose render of a row `comparable_state` compares.

    The serializer's `last_edit_state_serializer_class`, else its own class, rendering for
    no person (`RENDER_FOR_NO_PERSON_CONTEXT_KEY`): nothing in it is hidden from a reader.
    """
    state_serializer_class = getattr(serializer, "last_edit_state_serializer_class", None) or type(
        serializer
    )
    return state_serializer_class(
        context={**serializer.context, RENDER_FOR_NO_PERSON_CONTEXT_KEY: True}
    )


def comparable_state(
    state_serializer: serializers.BaseSerializer,
    instance: models.Model,
    *,
    without: Iterable[str] = (),
) -> dict:
    """Return the state of a row as two writes compare it: what a change of it changes.

    The row's render by `state_serializer` (`state_serializer_for`), its child rows
    included, without what a write changes while the row stays the same:
    - the keys of `VOLATILE_REPRESENTATION_KEYS` (timestamps, authorship, hashes);
    - a child row's `id` when the database assigns it (a child row the save recreates
      unchanged is the same), and its read-only link to its owner. A child whose
      primary key the client gives (a decision table section's UUID, which other
      children reference) keeps it: it is the row's identity;
    - the order of a list of child rows (a nested `many` serializer) and of a list of
      related ids (a `many` related field). Order that means something is stored in a
      field of the row (`order`), which is compared; a list inside a JSON value keeps
      its order. The order is taken on what is compared, after `without`.

    The last-edit tracker records an edit when this state changes. The node lock
    (`tables.services.machine_file_access.node_lock.NodeFileAccessLock`) refuses a save of
    a locked node when this state, without the node's free fields, changes: whatever this
    function leaves out is not guarded on a locked node. Change it only with both in mind.

    Args:
        without: Fields left out of the state before anything is compared or ordered;
            `<list field>.<field>` is that field of each item of the list.
    """
    return _normalize(
        state_serializer.to_representation(instance),
        state_serializer.fields,
        nested=False,
        keeps_id=True,
        without=_field_tree(without),
    )


# A tree of field names: a name with an empty subtree is left out whole; one with a
# subtree is kept, its own fields (of each item, for a list) left out by the subtree.
_FieldTree = dict[str, "_FieldTree"]


def _field_tree(paths: Iterable[str]) -> _FieldTree:
    tree: _FieldTree = {}
    for path in paths:
        node = tree
        for name in path.split("."):
            node = node.setdefault(name, {})
    return tree


def _normalize(
    value: Any, fields: Mapping | None, *, nested: bool, keeps_id: bool, without: _FieldTree
) -> Any:
    if isinstance(value, list):
        return [
            _normalize(item, fields, nested=nested, keeps_id=keeps_id, without=without)
            for item in value
        ]
    if not isinstance(value, Mapping):
        return value
    normalized = {}
    for key, item in value.items():
        field = fields.get(key) if fields is not None else None
        if key in VOLATILE_REPRESENTATION_KEYS or without.get(key) == {}:
            continue
        # A child row's server-assigned id and its read-only link to the owner change
        # when the row is recreated, so recreating an unchanged child row is not an edit.
        if nested and ((key == _CHILD_ROW_ID_KEY and not keeps_id) or _is_owner_reference(field)):
            continue
        # Nested serializers and keys added by to_representation() hold child rows;
        # any other field's value (JSON included) is compared as a whole.
        if field is None or isinstance(field, serializers.BaseSerializer):
            item = _normalize(
                item,
                _nested_fields(field),
                nested=True,
                keeps_id=_has_client_given_id(field),
                without=without.get(key, {}),
            )
        # Rows and ids come back in whatever order the database reads them.
        if isinstance(field, serializers.ListSerializer | serializers.ManyRelatedField):
            item = _in_canonical_order(item)
        normalized[key] = item
    return normalized


def _has_client_given_id(field: serializers.Field | None) -> bool:
    """Whether the rows of a nested serializer field have a primary key the client gives, not the database."""
    if isinstance(field, serializers.ListSerializer):
        field = field.child
    model = getattr(getattr(field, "Meta", None), "model", None)
    if model is None:
        return False
    primary_key = model._meta.pk
    return (
        not isinstance(primary_key, models.AutoField | models.BigAutoField | models.SmallAutoField)
        and primary_key.default is models.NOT_PROVIDED
        and primary_key.db_default is models.NOT_PROVIDED
    )


def _in_canonical_order(items: Any) -> Any:
    if not isinstance(items, list):
        return items
    return sorted(items, key=lambda item: json.dumps(item, sort_keys=True, default=str))


def _is_owner_reference(field: serializers.Field | None) -> bool:
    return isinstance(field, serializers.RelatedField) and field.read_only


def _nested_fields(field: serializers.Field | None) -> Mapping | None:
    if isinstance(field, serializers.ListSerializer):
        field = field.child
    if isinstance(field, serializers.Serializer):
        return field.fields
    return None


def _without(state: dict, keys: Iterable[str]) -> dict:
    return {key: value for key, value in state.items() if key not in keys}


def _owner_view(state: dict, canvas_fields: Mapping[str, tuple[str, ...]]) -> dict:
    return {
        key: _pick(value, canvas_fields[key]) if key in canvas_fields else value
        for key, value in state.items()
    }


def _pick(value: Any, keys: tuple[str, ...]) -> dict | None:
    if not isinstance(value, Mapping):
        return None
    return {key: value[key] for key in keys if key in value}
