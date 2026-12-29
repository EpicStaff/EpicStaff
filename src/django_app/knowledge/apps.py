from django.apps import AppConfig


class KnowledgeConfig(AppConfig):
    """Knowledge: collections, their documents, and the naive and graph RAG indexes built from them.

    The search settings of a Knowledge Retriever node stay in `tables` with the node. The
    shared mechanisms of `tables` that need knowledge rows learn about them here, except
    the collection recycle bin and the run walk, which `tables` names by label.
    """

    default_auto_field = "django.db.models.BigAutoField"
    name = "knowledge"

    def ready(self):
        from import_export.registry import entity_registry
        from rbac.governance.organization_deletion import register_participant

        # Imported for its side effect: it connects the NaiveRag signal receiver.
        import knowledge.signals  # noqa: F401
        from knowledge.import_export.export_definitions import (
            register_knowledge_export_definitions,
        )
        from knowledge.import_export.import_job_routes import (
            register_knowledge_import_job_routes,
        )
        from knowledge.import_export.strategies.source_collection import (
            SourceCollectionStrategy,
        )
        from knowledge.services.organization_deletion import KnowledgeOrganizationDeletion

        register_participant(KnowledgeOrganizationDeletion())
        entity_registry.register(SourceCollectionStrategy())
        register_knowledge_export_definitions()
        register_knowledge_import_job_routes()
