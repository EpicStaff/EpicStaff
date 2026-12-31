from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any, Protocol


class SecretBinder(Protocol):
    """Decides the secret names an import file gives and gives the secrets to what it imports.

    One serves one import. The framework knows no secret or code model: the app that owns
    them sets the binder on the import's IDMapper (see `hooks.register_import_setup`).
    """

    def resolve(self, names: Iterable[str]) -> None:
        """Decide `names` before the binding, creating the placeholders that are due.

        For an import that binds inside a block it rolls back (a paste): a placeholder
        created there would be rolled back with it.
        """

    def bind(self, python_code: Any, names: list[str], *, owner: Any) -> None:
        """Bind the saved `python_code` to the secrets `names` resolve to."""

    def link(
        self, name: str, *, owner: Any, is_suitable: Callable[[Any], bool] | None = None
    ) -> Any | None:
        """Return the secret `name` resolves to, for a created entity to link, or None.

        `is_suitable` tells whether an existing secret can serve the link; one that cannot
        is reported as missing. A placeholder is never asked about.
        """

    def require(self, named_secrets: Iterable[tuple[Any, list[str]]]) -> None:
        """Make sure the secrets named by text the import stores as it is exist, linking nothing.

        `named_secrets` pairs the owner of the text with the names it gives. For an import
        to call inside its transaction before its first strategy runs
        (`hooks.register_import_opening_step`).
        """

    def missing_secrets(self) -> list[dict]:
        """Return one entry per name left without a secret."""

    def summary_entry(self) -> dict:
        """Return the import summary's `Secret` entry, or `{}` when it has none."""


@dataclass
class EntityMapping:
    """How one entity of the file landed. `replaced` is a created entity written over an
    existing row in place (a flow imported by uuid with replace on); the summary still
    counts it as created."""

    old_id: int
    new_id: int
    was_created: bool
    replaced: bool = False


class IDMapper:
    """Where each entity of an import file landed, plus what the import reports beside it.

    Attributes:
        skipped: The file's entries the import left out, with their reason: the
            unsupported and switched-off ones (`preparation.leave_out_skipped_entities`),
            then those an import exclusion left out (`hooks.run_import_exclusions`), each
            in file order.
        secret_binder: Binds each saved code object to the secrets its `secret_names`
            name, finds the secret a created entity links to, decides the names the file
            gives in text, and collects what it created and what is missing. Every caller
            that runs strategies saving PythonCode or linking secrets must choose one:
            both import services get a `SecretDeclarationBinder` from their import setup;
            a version restore and a flow created from a version set `NoSecretBinding`, as
            they re-link the recorded secrets afterwards. None means nobody chose, and
            `chosen_secret_binder` refuses it rather than silently dropping the secrets
            the file names.
    """

    def __init__(self):
        self._mappings: dict[str, dict[int, EntityMapping]] = defaultdict(dict)
        self._warnings: list[str] = []
        self.skipped: list[dict] = []
        self.secret_binder: SecretBinder | None = None

    def add_warning(self, warning: str) -> None:
        """Record something the import changed or dropped; the import answer lists it."""
        self._warnings.append(warning)

    @property
    def warnings(self) -> list[str]:
        return list(self._warnings)

    def map(
        self,
        entity_type: str,
        old_id: int,
        new_id: int,
        was_created: bool = True,
        *,
        replaced: bool = False,
    ):
        self._mappings[entity_type][old_id] = EntityMapping(
            old_id=old_id, new_id=new_id, was_created=was_created, replaced=replaced
        )

    def get(self, entity_type: str, old_id: int) -> int:
        if entity_type not in self._mappings or old_id not in self._mappings[entity_type]:
            raise ValueError(f"No mapping found for {entity_type}:{old_id}")
        return self._mappings[entity_type][old_id].new_id

    def get_or_none(self, entity_type: str, old_id: int) -> int | None:
        mapping = self._mappings[entity_type].get(old_id)
        return mapping.new_id if mapping else None

    def has_mapping(self, entity_type: str, old_id: int) -> bool:
        return old_id in self._mappings[entity_type]

    def was_created(self, entity_type: str, old_id: int) -> bool:
        if entity_type not in self._mappings or old_id not in self._mappings[entity_type]:
            raise ValueError(f"No mapping found for {entity_type}:{old_id}")
        return self._mappings[entity_type][old_id].was_created

    def was_replaced(self, entity_type: str, old_id: int) -> bool:
        mapping = self._mappings[entity_type].get(old_id)
        return mapping is not None and mapping.replaced

    def get_created_count(self, entity_type: str) -> int:
        return sum(1 for mapping in self._mappings[entity_type].values() if mapping.was_created)

    def get_reused_count(self, entity_type: str) -> int:
        return sum(1 for mapping in self._mappings[entity_type].values() if not mapping.was_created)

    def get_new_ids(self, entity_type: str) -> list[int]:
        return [mapping.new_id for mapping in self._mappings[entity_type].values()]

    def get_created_ids(self, entity_type: str) -> list[int]:
        return [
            mapping.new_id
            for mapping in self._mappings[entity_type].values()
            if mapping.was_created
        ]

    def get_reused_ids(self, entity_type: str) -> list[int]:
        return [
            mapping.new_id
            for mapping in self._mappings[entity_type].values()
            if not mapping.was_created
        ]

    def get_detailed_summary(self, registry) -> dict:
        """Return the import answer: per entity type what was created and reused, plus `warnings`."""
        summary = {}

        for entity_type in self._mappings:
            if not registry.has_strategy(entity_type):
                continue

            strategy = registry.get_strategy(entity_type)

            created_mappings = [m for m in self._mappings[entity_type].values() if m.was_created]
            reused_mappings = [m for m in self._mappings[entity_type].values() if not m.was_created]

            summary[entity_type] = {
                "total": len(self._mappings[entity_type]),
                "created": {
                    "count": len(created_mappings),
                    "items": [self._serialize_entity(strategy, m.new_id) for m in created_mappings],
                },
                "reused": {
                    "count": len(reused_mappings),
                    "items": [self._serialize_entity(strategy, m.new_id) for m in reused_mappings],
                },
            }

        summary["warnings"] = self.warnings
        return summary

    def get_import_summary(self, registry) -> dict:
        """Return `get_detailed_summary` plus the `secret_binder`'s `Secret` entry, when it has one.

        The secrets an import created or found are listed like every other entity type;
        the missing ones (`secret_binder.missing_secrets()`) are not part of it.
        """
        return {**self.get_detailed_summary(registry), **self.secret_binder.summary_entry()}

    def _serialize_entity(self, strategy, entity_id):
        instance = strategy.get_instance(entity_id)
        if not instance:
            return {"id": entity_id, "error": "Not found"}

        return strategy.get_preview_data(instance)
