from rest_framework import serializers
from tables.serializers.utils.bulk_ids import StrictPositiveIntegerField
from tables.serializers.utils.list_fields import BoundedListField

from import_export.models import TransferJob

# Largest number of items one export job may carry, the same as one bulk request.
EXPORT_JOB_MAX_IDS = 500


class ExportJobCreateSerializer(serializers.Serializer):
    """Body of an `export-jobs` action that takes only the items to export.

    Knowledge collections, tools, MCP tools and audit filter presets.
    """

    ids = BoundedListField(
        child=StrictPositiveIntegerField(),
        allow_empty=False,
        max_length=EXPORT_JOB_MAX_IDS,
        help_text=f"IDs of the items to export, at most {EXPORT_JOB_MAX_IDS}.",
    )

    def validate_ids(self, ids: list[int]) -> list[int]:
        # The job compares the number of rows found against len(ids), so a
        # repeated id would otherwise be reported as a missing item.
        return list(dict.fromkeys(ids))


class KnowledgeExportJobCreateSerializer(ExportJobCreateSerializer):
    """Body of an `export-jobs` action whose archive may carry knowledge collections.

    `POST /api/graphs/export-jobs/` and `POST /api/agent-definitions/export-jobs/`.
    """

    include_knowledge = serializers.BooleanField(
        default=True,
        help_text="Carry the knowledge collections the exported items use, with their files.",
    )


class ExportJobCreatedSerializer(serializers.Serializer):
    job_id = serializers.UUIDField()


class TransferJobDownloadTicketSerializer(serializers.Serializer):
    download_url = serializers.CharField(
        help_text="Path of the archive download, carrying a one-time `ticket`; "
        "needs no Authorization header."
    )


class TransferJobsClearedSerializer(serializers.Serializer):
    deleted = serializers.IntegerField(help_text="Number of jobs removed; 0 when none was.")


class ImportJobQuerySerializer(serializers.Serializer):
    """Query parameters of an import-job upload; a parameter it does not declare is refused.

    Validate a plain dict (`request.query_params.dict()`), not the QueryDict: DRF reads
    an absent boolean of a QueryDict as false instead of applying its default.
    """

    file_name = serializers.CharField(
        required=False,
        allow_blank=True,
        max_length=255,
        help_text="Name of the uploaded file, shown in the job list. The body is raw, "
        "so it carries no name of its own.",
    )

    def validate(self, attrs):
        unknown = sorted(set(self.initial_data) - set(self.fields))
        if unknown:
            raise serializers.ValidationError(dict.fromkeys(unknown, "Unknown query parameter."))
        return attrs


class TransferJobSerializer(serializers.ModelSerializer):
    class Meta:
        model = TransferJob
        fields = [
            "id",
            "kind",
            "main_entity",
            "display_name",
            "status",
            "file_name",
            "result",
            "error",
            "created_at",
            "finished_at",
            "expires_at",
        ]
        read_only_fields = fields


class TransferJobListQuerySerializer(serializers.Serializer):
    """Query of `GET /api/transfer-jobs/`; every filter is optional."""

    status = serializers.ListField(
        child=serializers.ChoiceField(choices=TransferJob.Status.choices),
        required=False,
        help_text="Repeat to keep jobs in any of several statuses.",
    )
    kind = serializers.ChoiceField(choices=TransferJob.Kind.choices, required=False)


class InspectImportRequestSerializer(serializers.Serializer):
    file = serializers.FileField()
