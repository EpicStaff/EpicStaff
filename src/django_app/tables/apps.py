import sys

from django.apps import AppConfig
from django.conf import settings
from loguru import logger


class TablesConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "tables"

    def ready(self):
        # ruff: noqa: F401
        from import_export.hooks import (
            register_import_opening_step,
            register_import_pre_transform,
            register_import_setup,
        )
        from import_export.registry import entity_registry
        from import_export.services.inspect_service import register_review_section
        from rbac.governance.authorship import register_snapshot_scrubber
        from rbac.governance.organization_deletion import register_participant
        from rbac.profile.preferences.sections import register_preference_section

        import tables.signals.flow_assistant_signals
        import tables.signals.graph_signals
        import tables.signals.profile_signals
        import tables.signals.python_code_signals
        import tables.signals.python_code_tool_config_signals
        import tables.signals.schedule_signals
        import tables.signals.session_signals
        import tables.signals.telegram_signals
        import tables.signals.webhook_signals
        from tables.graph_versioning.snapshot_authorship import VersionSnapshotAuthorshipScrubber
        from tables.import_export.default_model_choices import resolve_default_model_choices
        from tables.import_export.export_definitions import register_tables_export_definitions
        from tables.import_export.import_guards import register_tables_import_guards
        from tables.import_export.import_job_routes import register_tables_import_job_routes
        from tables.import_export.review_projectors import register_tables_review_projectors
        from tables.import_export.secret_binding import (
            choose_secret_binder,
            require_marked_secrets,
        )
        from tables.import_export.services.secret_review import review_named_secrets
        from tables.import_export.strategies import (
            audit_filter_preset,
            graph,
            label,
            session,
            tags,
            webhook,
        )
        from tables.import_export.strategies.nodes import (
            agent_node,
            audio_transcription_node,
            classification_decision_table_node,
            decision_table_node,
            end_node,
            file_extractor_node,
            human_approval_node,
            key_value_node,
            knowledge_node,
            note_node,
            python_node,
            schedule_trigger_node,
            start_node,
            subgraph_node,
            task_node,
            telegram_trigger_node,
            webhook_trigger_node,
        )
        from tables.serializers.profile_preference_serializers import (
            CodePreferencesSerializer,
            ListsPreferencesSerializer,
        )
        from tables.services.chat_organization_deletion import ChatOrganizationDeletion
        from tables.services.converter_service import ConverterService
        from tables.services.organization_deletion import TablesOrganizationDeletion
        from tables.services.organization_run_admission import ActiveOrganizationRunCheck
        from tables.services.redis_service import RedisService
        from tables.services.run_admission import register_run_admission_check
        from tables.services.run_python_code_service import RunPythonCodeService
        from tables.services.schedule_trigger_service import ScheduleTriggerService
        from tables.services.session_manager_service import SessionManagerService
        from tables.services.spend.run_admission import SpendLimitRunCheck
        from tables.services.telegram_trigger_service import TelegramTriggerService
        from tables.services.webhook_trigger_service import WebhookTriggerService

        if "runserver" in sys.argv:
            logger.info(f"{settings.DEBUG=}")

        # The spend job runs only under a web server, never in a migration, a management
        # command or a test (the same detection as the plugin retention scheduler).
        argv0 = sys.argv[0] if sys.argv else ""
        if "runserver" in sys.argv or any(
            server in argv0 for server in ("gunicorn", "uvicorn", "daphne")
        ):
            from tables.services.spend.scheduler import start_spend_job_if_owner

            start_spend_job_if_owner()

        redis_service = RedisService()
        converter_service = ConverterService()
        session_manager_service = SessionManagerService(
            redis_service=redis_service,
            converter_service=converter_service,
        )
        RunPythonCodeService()
        webhook_trigger_service = WebhookTriggerService(
            session_manager_service=session_manager_service,
            redis_service=redis_service,
            converter_service=converter_service,
        )
        TelegramTriggerService(
            session_manager_service=session_manager_service,
            webhook_trigger_service=webhook_trigger_service,
        )
        ScheduleTriggerService(session_manager_service=session_manager_service)

        register_participant(TablesOrganizationDeletion())
        # The chat service keeps an organization's conversations in its own database.
        register_participant(ChatOrganizationDeletion())
        # tables comes before plugins in INSTALLED_APPS, so this check runs before the plugin guard.
        register_run_admission_check(ActiveOrganizationRunCheck())
        register_run_admission_check(SpendLimitRunCheck())
        register_snapshot_scrubber(VersionSnapshotAuthorshipScrubber())
        register_preference_section("code", CodePreferencesSerializer)
        register_preference_section("lists", ListsPreferencesSerializer)

        # The import/export strategies and hooks of the flows and what only flows use.
        # Every other owner app registers its own from its `ready()`.
        entity_registry.register(graph.GraphStrategy())
        entity_registry.register(session.SessionStrategy())
        entity_registry.register(label.LabelStrategy())
        entity_registry.register(audit_filter_preset.AuditFilterPresetStrategy())
        entity_registry.register(webhook.WebhookTriggerStrategy())
        entity_registry.register(tags.GraphTagStrategy())
        entity_registry.register(start_node.StartNodeStrategy())
        entity_registry.register(python_node.PythonNodeStrategy())
        entity_registry.register(audio_transcription_node.AudioTranscriptionNodeStrategy())
        entity_registry.register(file_extractor_node.FileExtractorNodeStrategy())
        entity_registry.register(key_value_node.KeyValueNodeStrategy())
        entity_registry.register(telegram_trigger_node.TelegramTriggerNodeStrategy())
        entity_registry.register(webhook_trigger_node.WebhookTriggerNodeStrategy())
        entity_registry.register(decision_table_node.DecisionTableNodeStrategy())
        entity_registry.register(
            classification_decision_table_node.ClassificationDecisionTableNodeStrategy()
        )
        entity_registry.register(subgraph_node.SubgraphNodeStrategy())
        entity_registry.register(end_node.EndNodeStrategy())
        entity_registry.register(note_node.NoteNodeStrategy())
        entity_registry.register(schedule_trigger_node.ScheduleTriggerNodeStrategy())
        entity_registry.register(agent_node.AgentNodeStrategy())
        entity_registry.register(task_node.TaskNodeStrategy())
        entity_registry.register(knowledge_node.KnowledgeNodeStrategy())
        entity_registry.register(human_approval_node.HumanApprovalNodeStrategy())
        register_tables_export_definitions()
        register_tables_review_projectors()
        register_tables_import_job_routes()
        register_tables_import_guards()
        register_import_setup(choose_secret_binder)
        register_import_opening_step(require_marked_secrets)
        register_review_section(review_named_secrets)
        register_import_pre_transform(resolve_default_model_choices)
