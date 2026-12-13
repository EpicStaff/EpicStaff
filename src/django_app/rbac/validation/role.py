from typing import Any

from rbac.access.bitmask import actions_to_bitmask
from rbac.access.catalog import (
    ACTION_METADATA,
    applicable_actions_for,
    platform_actions_for,
)
from rbac.access.entity_permissions.registry import ENTITY_PERMISSION_KINDS
from rbac.models.enums import BuiltInRole
from rbac.validation.base import BaseRBACValidator, FieldError

_RESERVED_NAMES = frozenset(
    name.lower()
    for name in (
        BuiltInRole.SUPERADMIN,
        BuiltInRole.ORG_ADMIN,
        BuiltInRole.MEMBER,
        BuiltInRole.VIEWER,
        # The UI shows the built-in Member role as "Editor"; a custom "Editor" would look identical.
        "Editor",
    )
)
_MAX_NAME = 255
_MAX_DESCRIPTION = 1000
# Most own-rule changes one save may list: each costs work on the save and its dry run.
ENTITY_PERMISSION_CHANGES_MAX = 5000
# The keys that give or remove actions on every item of a kind; both take the same shape.
_EVERYWHERE_FIELDS = ("give_actions_everywhere", "remove_actions_everywhere")
_KEEP_EXISTING_FIELD = "keep_existing_item_actions"
# A tuple, not a set: a submitted action that is not text must compare, not fail to hash.
_ACTION_CODES = tuple(entry["code"] for entry in ACTION_METADATA)


class RoleValidationService(BaseRBACValidator):
    """Static validation for custom-role write payloads. Uniqueness and
    the ceiling/authorization rules are enforced in RoleManagementService
    (they need DB + caller context), and what a role may hold on a resource
    type or an item in RolePermissionEditor (it needs the role and the stored
    items). Returns cleaned payloads with action-code lists already converted
    to bitmasks."""

    def validate_create(self, data: dict) -> dict:
        errors: list[FieldError] = []
        errors.extend(self._validate_positive_int_field("org_id", data.get("org_id")))
        errors.extend(self._validate_name(data.get("name")))
        errors.extend(self._validate_description(data.get("description")))
        permissions, auto_grant, perm_errors = self._validate_permissions(data.get("permissions"))
        errors.extend(perm_errors)
        rule_changes, rule_errors = self._validate_entity_permission_changes(
            data.get("entity_permission_changes")
        )
        errors.extend(rule_errors)
        everywhere = {}
        for field in _EVERYWHERE_FIELDS:
            everywhere[field], everywhere_errors = self._validate_actions_everywhere(
                field, data.get(field)
            )
            errors.extend(everywhere_errors)
        keep_existing = data.get(_KEEP_EXISTING_FIELD)
        errors.extend(self._keep_existing_item_actions_errors(keep_existing))
        self._raise_if_any(errors)
        return {
            "org_id": int(data["org_id"]),
            "name": data["name"].strip(),
            "description": self._clean_description(data.get("description")),
            "permissions": permissions,
            "auto_grant_new_entities": auto_grant,
            "entity_permission_changes": rule_changes,
            **everywhere,
            _KEEP_EXISTING_FIELD: keep_existing,
        }

    def validate_duplicate(self, data: dict) -> dict:
        """Clean the body of a duplicate: a name, an optional description and target org."""
        org_id = data.get("org_id")
        errors: list[FieldError] = [
            *([] if org_id is None else self._validate_positive_int_field("org_id", org_id)),
            *self._validate_name(data.get("name")),
            *self._validate_description(data.get("description")),
        ]
        self._raise_if_any(errors)
        return {
            "org_id": None if org_id is None else int(org_id),
            "name": data["name"].strip(),
            "description": self._clean_description(data.get("description")),
        }

    def validate_update(self, data: dict) -> dict:
        cleaned: dict = {}
        errors: list[FieldError] = []
        if "name" in data:
            name_errors = self._validate_name(data.get("name"))
            errors.extend(name_errors)
            if not name_errors:
                cleaned["name"] = data["name"].strip()
        if "description" in data:
            desc_errors = self._validate_description(data.get("description"))
            errors.extend(desc_errors)
            if not desc_errors:
                cleaned["description"] = self._clean_description(data.get("description"))
        if "permissions" in data:
            permissions, auto_grant, perm_errors = self._validate_permissions(
                data.get("permissions")
            )
            errors.extend(perm_errors)
            if not perm_errors:
                cleaned["permissions"] = permissions
                cleaned["auto_grant_new_entities"] = auto_grant
        if "entity_permission_changes" in data:
            rule_changes, rule_errors = self._validate_entity_permission_changes(
                data.get("entity_permission_changes")
            )
            errors.extend(rule_errors)
            if not rule_errors:
                cleaned["entity_permission_changes"] = rule_changes
        for field in _EVERYWHERE_FIELDS:
            if field in data:
                actions_everywhere, everywhere_errors = self._validate_actions_everywhere(
                    field, data.get(field)
                )
                errors.extend(everywhere_errors)
                if not everywhere_errors:
                    cleaned[field] = actions_everywhere
        if _KEEP_EXISTING_FIELD in data:
            keep_existing = data[_KEEP_EXISTING_FIELD]
            keep_existing_errors = self._keep_existing_item_actions_errors(keep_existing)
            errors.extend(keep_existing_errors)
            if not keep_existing_errors:
                cleaned[_KEEP_EXISTING_FIELD] = keep_existing
        self._raise_if_any(errors)
        return cleaned

    # ---- field helpers ----

    def _validate_name(self, value: Any) -> list[FieldError]:
        errors = self._require_nonblank_string("name", value)
        if errors:
            return errors
        trimmed = value.strip()
        if len(trimmed) == 0:
            return [FieldError("name", value, "Must not be blank.")]
        if len(trimmed) > _MAX_NAME:
            return [FieldError("name", value, f"Must be {_MAX_NAME} characters or fewer.")]
        if trimmed.lower() in _RESERVED_NAMES:
            return [FieldError("name", value, "This name is reserved for built-in roles.")]
        return []

    def _validate_description(self, value: Any) -> list[FieldError]:
        if value is None:
            return []
        if not isinstance(value, str):
            return [FieldError("description", value, "Must be a string or null.")]
        if len(value) > _MAX_DESCRIPTION:
            return [
                FieldError(
                    "description",
                    value,
                    f"Must be {_MAX_DESCRIPTION} characters or fewer.",
                )
            ]
        return []

    @staticmethod
    def _clean_description(value: Any) -> Any:
        if value is None:
            return None
        trimmed = value.strip()
        return trimmed or None

    def _validate_permissions(
        self, value: Any
    ) -> tuple[list[dict], dict[str, bool], list[FieldError]]:
        """Return the cleaned Default Actions, the new-items setting of the resource
        types that state it, and the errors."""
        if value is None:
            return [], {}, []
        if not isinstance(value, list):
            return [], {}, [FieldError("permissions", value, "Must be a list.")]

        cleaned: list[dict] = []
        auto_grant: dict[str, bool] = {}
        errors: list[FieldError] = []
        seen_resource_types: set = set()
        for index, entry in enumerate(value):
            field = f"permissions[{index}]"
            if not isinstance(entry, dict):
                errors.append(FieldError(field, entry, "Must be an object."))
                continue
            resource_type = entry.get("resource_type")
            actions = entry.get("actions", [])
            applicable = applicable_actions_for(resource_type) if resource_type else []
            if not applicable:
                errors.append(
                    FieldError(
                        f"{field}.resource_type",
                        resource_type,
                        "Unknown resource type.",
                    )
                )
                continue
            if resource_type in seen_resource_types:
                errors.append(
                    FieldError(
                        f"{field}.resource_type",
                        resource_type,
                        "Duplicate resource_type; list each resource at most once.",
                    )
                )
                continue
            seen_resource_types.add(resource_type)
            # Read before the actions: a type granted nothing still states its setting.
            if "auto_grant_new_entities" in entry:
                applies_to_new_items = entry["auto_grant_new_entities"]
                if not isinstance(applies_to_new_items, bool):
                    errors.append(
                        FieldError(
                            f"{field}.auto_grant_new_entities",
                            applies_to_new_items,
                            "Must be true or false.",
                        )
                    )
                    continue
                auto_grant[resource_type] = applies_to_new_items
            if not isinstance(actions, list):
                errors.append(FieldError(f"{field}.actions", actions, "Must be a list."))
                continue
            platform = platform_actions_for(resource_type)
            bad_platform = [a for a in actions if a in platform]
            if bad_platform:
                errors.append(
                    FieldError(
                        f"{field}.{resource_type}.actions",
                        actions,
                        f"Actions {bad_platform} are platform-level (superadmin-only) "
                        f"and cannot be granted.",
                    )
                )
                continue
            bad = [a for a in actions if a not in applicable]
            if bad:
                errors.append(
                    FieldError(
                        f"{field}.{resource_type}.actions",
                        actions,
                        f"Actions {bad} are not applicable to {resource_type}.",
                    )
                )
                continue
            bitmask = actions_to_bitmask(actions)
            if bitmask != 0:
                cleaned.append({"resource_type": resource_type, "bitmask": bitmask})
        return cleaned, auto_grant, errors

    def _validate_entity_permission_changes(
        self, value: Any
    ) -> tuple[list[dict], list[FieldError]]:
        """Return the cleaned changes of own rules on items, and the errors.

        Each change is cleaned to `{entity_kind, entity_id, bitmask, include_inside}`; a
        `bitmask` of None removes the rule, and `include_inside` on a folder also removes
        the rules inside it, whatever the folder gets. Whether the item exists, is a
        folder and may hold the actions is not decided here.
        """
        if value is None:
            return [], []
        if not isinstance(value, list):
            return [], [FieldError("entity_permission_changes", value, "Must be a list.")]
        if len(value) > ENTITY_PERMISSION_CHANGES_MAX:
            reason = f"List at most {ENTITY_PERMISSION_CHANGES_MAX} changes in one save."
            # The list itself is not echoed back: it is what was too large.
            return [], [FieldError("entity_permission_changes", len(value), reason)]

        cleaned: list[dict] = []
        errors: list[FieldError] = []
        for index, entry in enumerate(value):
            field = f"entity_permission_changes[{index}]"
            if not isinstance(entry, dict):
                errors.append(FieldError(field, entry, "Must be an object."))
                continue
            entry_errors = [
                *self._entity_kind_errors(field, entry.get("entity_kind")),
                *self._entity_id_errors(field, entry.get("entity_id")),
                *self._rule_actions_errors(field, entry),
                *self._include_inside_errors(field, entry),
            ]
            errors.extend(entry_errors)
            if not entry_errors:
                actions = entry["actions"]
                cleaned.append(
                    {
                        "entity_kind": entry["entity_kind"],
                        "entity_id": entry["entity_id"],
                        "bitmask": None if actions is None else actions_to_bitmask(actions),
                        "include_inside": entry.get("include_inside", False),
                    }
                )
        return cleaned, errors

    def _validate_actions_everywhere(
        self, field: str, value: Any
    ) -> tuple[list[dict], list[FieldError]]:
        """Return the cleaned actions given or removed on every item of a kind, and the errors.

        Each entry is cleaned to `{entity_kind, bitmask}`; a kind is listed once at most.
        That a set given everywhere holds View next to any other action is checked by
        `RolePermissionEditor`, with the other "every action needs View" rules.
        """
        if value is None:
            return [], []
        if not isinstance(value, list):
            return [], [FieldError(field, value, "Must be a list.")]
        cleaned: list[dict] = []
        errors: list[FieldError] = []
        for index, entry in enumerate(value):
            entry_field = f"{field}[{index}]"
            if not isinstance(entry, dict):
                errors.append(FieldError(entry_field, entry, "Must be an object."))
                continue
            entity_kind = entry.get("entity_kind")
            entry_errors = [
                *self._entity_kind_errors(entry_field, entity_kind),
                *self._everywhere_actions_errors(entry_field, entry.get("actions")),
            ]
            if not entry_errors and any(listed["entity_kind"] == entity_kind for listed in cleaned):
                reason = "Listed more than once; list each kind at most once."
                entry_errors.append(FieldError(f"{entry_field}.entity_kind", entity_kind, reason))
            errors.extend(entry_errors)
            if not entry_errors:
                bitmask = actions_to_bitmask(entry["actions"])
                cleaned.append({"entity_kind": entity_kind, "bitmask": bitmask})
        return cleaned, errors

    @staticmethod
    def _everywhere_actions_errors(field: str, actions: Any) -> list[FieldError]:
        if not isinstance(actions, list):
            return [FieldError(f"{field}.actions", actions, "Must be a list.")]
        # An empty list asks for nothing, and an empty removal would still drop the
        # actions an item holds without View.
        if not actions:
            return [FieldError(f"{field}.actions", actions, "Name at least one action.")]
        unknown = [action for action in actions if action not in _ACTION_CODES]
        if unknown:
            return [FieldError(f"{field}.actions", actions, f"Unknown actions {unknown}.")]
        return []

    @staticmethod
    def _entity_kind_errors(field: str, entity_kind: Any) -> list[FieldError]:
        if isinstance(entity_kind, str) and entity_kind in ENTITY_PERMISSION_KINDS:
            return []
        return [FieldError(f"{field}.entity_kind", entity_kind, "Unknown entity kind.")]

    @staticmethod
    def _entity_id_errors(field: str, entity_id: Any) -> list[FieldError]:
        # Never converted: `"7"` or `7.5` read leniently would name another item, and
        # `True` is an `int` to Python.
        if isinstance(entity_id, int) and not isinstance(entity_id, bool):
            return []
        return [FieldError(f"{field}.entity_id", entity_id, "Must be an integer.")]

    @staticmethod
    def _keep_existing_item_actions_errors(value: Any) -> list[FieldError]:
        # None is "not given": whether the save needs it is decided by RolePermissionEditor.
        if value is None or isinstance(value, bool):
            return []
        return [FieldError(_KEEP_EXISTING_FIELD, value, "Must be true or false.")]

    @staticmethod
    def _include_inside_errors(field: str, entry: dict) -> list[FieldError]:
        include_inside = entry.get("include_inside", False)
        if not isinstance(include_inside, bool):
            return [FieldError(f"{field}.include_inside", include_inside, "Must be true or false.")]
        return []

    @staticmethod
    def _rule_actions_errors(field: str, entry: dict) -> list[FieldError]:
        # Leaving `actions` out is refused: only an explicit null removes a rule.
        if "actions" not in entry:
            return [FieldError(f"{field}.actions", None, "This field is required.")]
        actions = entry["actions"]
        if actions is None:
            return []
        if not isinstance(actions, list):
            return [FieldError(f"{field}.actions", actions, "Must be a list or null.")]
        unknown = [action for action in actions if action not in _ACTION_CODES]
        if unknown:
            return [FieldError(f"{field}.actions", actions, f"Unknown actions {unknown}.")]
        return []
