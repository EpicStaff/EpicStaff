from collections.abc import Callable

from import_export.constants import DEPENDENCY_ORDER
from import_export.strategies.base import EntityImportExportStrategy


def _always_enabled() -> bool:
    return True


class EntityRegistry:
    def __init__(self):
        self._strategies = {}
        self._enabled_checks: dict[str, Callable[[], bool]] = {}

    def register(
        self,
        strategy: EntityImportExportStrategy,
        *,
        is_enabled: Callable[[], bool] = _always_enabled,
    ):
        """Register `strategy` for its entity type.

        `is_enabled` is asked on every import and import review (see `is_enabled`), so
        an entity type can follow a feature switch; by default it is always on.
        """
        self._strategies[strategy.entity_type] = strategy
        self._enabled_checks[strategy.entity_type] = is_enabled

    def get_strategy(self, entity_type: str) -> EntityImportExportStrategy:
        return self._strategies[entity_type]

    def has_strategy(self, entity_type: str) -> bool:
        return entity_type in self._strategies

    def strategies(self) -> list[EntityImportExportStrategy]:
        """Every registered strategy once, in import order.

        The types of DEPENDENCY_ORDER in that order, then those it does not list (a
        session) in registration order. The order the framework asks strategies in
        wherever it asks all of them (shape checks, preparation).
        """
        ordered_types = dict.fromkeys(
            entity_type for entity_type in DEPENDENCY_ORDER if entity_type in self._strategies
        )
        ordered_types.update(dict.fromkeys(self._strategies))
        return [self._strategies[entity_type] for entity_type in ordered_types]

    def is_enabled(self, entity_type: str) -> bool:
        """Whether an import creates `entity_type`; a switched-off one is left out of the file.

        A type without a strategy counts as enabled: it is not switched off, only
        unsupported, and `leave_out_skipped_entities` reports the unsupported types
        (`UNSUPPORTED_ENTITY_TYPES`) on their own.
        """
        check = self._enabled_checks.get(entity_type)
        return check is None or check()


entity_registry = EntityRegistry()
