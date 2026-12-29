from import_export.strategies.base import EntityImportExportStrategy


class ImportContext:
    """What one import run remembers so that its rollback can undo work outside the database.

    A strategy that creates something the import's transaction does not cover (a row in
    another service, a file in object storage) adds what it needs to undo it to its own
    list (`created_by`) as soon as it exists. When the import fails, `discard_created`
    hands each list back to its strategy. Strategies reach the context through the
    `import_context` keyword argument of `import_entity` and `create_entity`; a caller
    that passes none gets no rollback of such work.
    """

    def __init__(self):
        self._created_by_strategy: dict[EntityImportExportStrategy, list] = {}

    def created_by(self, strategy: EntityImportExportStrategy) -> list:
        """Return the list `strategy` adds its undo records to; the same list on every call."""
        return self._created_by_strategy.setdefault(strategy, [])

    def discard_created(self) -> None:
        """Hand every strategy's list to its `discard_created`, the last strategy to create first.

        Reverse order of creation, as a later creation may depend on an earlier one (a
        venv installs the custom libraries created before it).
        """
        for strategy, created in reversed(self._created_by_strategy.items()):
            strategy.discard_created(created)
