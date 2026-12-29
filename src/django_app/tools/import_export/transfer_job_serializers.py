from import_export.serializers import EXPORT_JOB_MAX_IDS
from rest_framework import serializers
from tables.serializers.utils.bulk_ids import StrictPositiveIntegerField
from tables.serializers.utils.list_fields import BoundedListField

from tools.import_export.constants import TOOL_ENTITY_TYPES


class ToolsExportJobCreateSerializer(serializers.Serializer):
    """Body of `POST /api/tools/export-jobs/`: the ids of each tool type, at least one in all."""

    def get_fields(self):
        return {
            key: BoundedListField(
                child=StrictPositiveIntegerField(),
                required=False,
                max_length=EXPORT_JOB_MAX_IDS,
                help_text=f"IDs of the tools of this type to export; at most {EXPORT_JOB_MAX_IDS} "
                "in all lists together.",
            )
            for key in TOOL_ENTITY_TYPES
        }

    def validate(self, attrs: dict) -> dict:
        # A repeated id would otherwise count twice against the limit.
        ids_by_key = {key: list(dict.fromkeys(ids)) for key, ids in attrs.items()}
        total = sum(len(ids) for ids in ids_by_key.values())
        if total == 0:
            raise serializers.ValidationError("Choose at least one tool to export.")
        if total > EXPORT_JOB_MAX_IDS:
            raise serializers.ValidationError(
                f"At most {EXPORT_JOB_MAX_IDS} tools can be exported at once."
            )
        return ids_by_key
