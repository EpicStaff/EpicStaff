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
        from rbac.governance.organization_deletion import register_participant

        # Imported for its side effect: it connects the NaiveRag signal receiver.
        import knowledge.signals  # noqa: F401
        from knowledge.services.organization_deletion import KnowledgeOrganizationDeletion

        register_participant(KnowledgeOrganizationDeletion())
