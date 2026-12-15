from django.core.files.storage import default_storage
from django.db.models import QuerySet
from loguru import logger
from rbac.governance.delete_collector import ModelCount
from rbac.governance.organization_deletion import OrganizationDeletionCounts
from rbac.models import Organization
from tables.exceptions import OrganizationStoragePurgeError
from tables.services.organization_deletion import STORAGE_FILES, linked_only_to

from realtime.models import ConversationRecording, RealtimeAgentChat

REALTIME_RESOURCE_NAMES: dict[str, str] = {
    # org cascade -- direct
    "realtime.OpenAIRealtimeConfig": "realtime_configs",
    "realtime.ElevenLabsRealtimeConfig": "realtime_configs",
    "realtime.GeminiRealtimeConfig": "realtime_configs",
    "realtime.RealtimeSessionItem": "realtime_configs",
    "realtime.RealtimeChannel": "realtime_channels",
    # org cascade -- swept (SET_NULL-only reachable, removed by
    # RealtimeOrganizationDeletion.sweep, not the Collector)
    "realtime.RealtimeAgentChat": "realtime_agent_chats",
}

# Listed so the coverage-guard tests can tell "known, meant to be silent" apart from
# "nobody mapped this yet".
REALTIME_EXCLUDED_RESOURCE_LABELS: frozenset[str] = frozenset(
    {
        # The swept ConversationRecording DB row -- its audio file is already
        # counted via the "storage_files" external artifact.
        "realtime.ConversationRecording",
        # RealtimeChannel sub-detail, implied by "realtime_channels":
        "realtime.TwilioChannel",
        # RealtimeAgentDefinition is a 1:1 extension of AgentDefinition, implied
        # by "agent_definitions":
        "realtime.RealtimeAgentDefinition",
    }
)


class RealtimeOrganizationDeletion:
    """Count and sweep an organization's voice chats and their recordings.

    A chat links to its organization only through its provider configs, which the
    Collector cascade sets to null, so the chats would outlive the organization.
    """

    def resource_names(self) -> dict[str, str]:
        return dict(REALTIME_RESOURCE_NAMES)

    def excluded_resource_labels(self) -> frozenset[str]:
        return REALTIME_EXCLUDED_RESOURCE_LABELS

    def count_external_artifacts(self, organization: Organization) -> dict[str, int]:
        # The recording files are counted by `count`, from the rows that name them.
        return {}

    def count(self, organization: Organization) -> OrganizationDeletionCounts:
        """Count the chats and recordings `sweep` would remove, and the recording files, without writing anything."""
        chats = self._chats(organization)
        by_model: list[ModelCount] = []
        chat_count = chats.count()
        if chat_count:
            by_model.append(ModelCount(model=RealtimeAgentChat._meta.label, count=chat_count))
        recording_count = ConversationRecording.objects.filter(rt_agent_chat__in=chats).count()
        if recording_count:
            by_model.append(
                ModelCount(model=ConversationRecording._meta.label, count=recording_count)
            )
        return OrganizationDeletionCounts(
            by_model=by_model, external_counts={STORAGE_FILES: recording_count}
        )

    def sweep(self, organization: Organization) -> None:
        """Delete the recording files of the organization's chats, then the chats.

        The files go first, inside the delete's transaction, so a file that cannot be
        deleted refuses the whole delete. They are on the local disk (`default` is a
        FileSystemStorage), so no network call is made under the delete's locks.

        Raises:
            OrganizationStoragePurgeError: A recording file could not be deleted.
        """
        chats = self._chats(organization)
        recording_files = [
            name
            for name in ConversationRecording.objects.filter(rt_agent_chat__in=chats).values_list(
                "file", flat=True
            )
            if name
        ]
        self._delete_recording_files(recording_files)
        # Each cascaded ConversationRecording also sends post_delete, whose receiver deletes
        # its file after commit; it is gone already, which the receiver tolerates.
        chats.delete()

    @staticmethod
    def _chats(organization: Organization) -> QuerySet:
        return RealtimeAgentChat.objects.filter(
            linked_only_to(organization, "openai_config", "elevenlabs_config", "gemini_config")
        )

    @staticmethod
    def _delete_recording_files(recording_files: list[str]) -> None:
        try:
            for name in recording_files:
                default_storage.delete(name)
        # Broad on purpose: any failure of the file storage means a recording would
        # outlive the organization. Nothing is swallowed.
        except Exception as exc:
            logger.error(
                "RealtimeOrganizationDeletion recording_delete_failed error={error}",
                error=exc,
            )
            raise OrganizationStoragePurgeError() from exc
