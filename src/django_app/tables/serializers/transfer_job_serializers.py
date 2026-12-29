from import_export.serializers import ImportJobQuerySerializer
from rest_framework import serializers
from tables.serializers.serializers import SessionExportAllSerializer
from tables.serializers.utils.bulk_ids import StrictPositiveIntegerField
from tables.serializers.utils.list_fields import BoundedListField

# Largest number of sessions one session export may carry, picked or matched by filters.
SESSION_EXPORT_MAX_IDS = 10000

EXPORT_FORMATS = ("json", "csv")


class SessionExportJobCreateSerializer(SessionExportAllSerializer):
    """Body of `POST /api/sessions/export-jobs/`: either `ids`, or the filters of the session list.

    Without `ids`, every top-level session matching the filters is exported (no
    filter at all exports every session of the organization).
    """

    ids = BoundedListField(
        child=StrictPositiveIntegerField(),
        allow_empty=False,
        required=False,
        max_length=SESSION_EXPORT_MAX_IDS,
        help_text=f"IDs of the sessions to export, at most {SESSION_EXPORT_MAX_IDS}. "
        "Leave out to export the sessions matching the filters instead.",
    )
    export_format = serializers.ChoiceField(
        choices=EXPORT_FORMATS,
        default="json",
        help_text="`json` puts `sessions.json` into the archive, `csv` puts `sessions.csv` "
        "(one row per session message).",
    )

    def validate_ids(self, ids: list[int]) -> list[int]:
        return list(dict.fromkeys(ids))

    def validate(self, attrs):
        filters = set(attrs) - {"ids", "export_format"}
        if "ids" in attrs and filters:
            raise serializers.ValidationError(
                f"Send either ids or filters, not both (got {', '.join(sorted(filters))})."
            )
        return attrs


class ClassificationDecisionTableExportJobCreateSerializer(serializers.Serializer):
    """Body of `POST /api/classification-decision-table-node/export-jobs/`: one node."""

    ids = BoundedListField(
        child=StrictPositiveIntegerField(),
        allow_empty=False,
        max_length=1,
        help_text="The ID of the one node to export.",
    )
    export_format = serializers.ChoiceField(
        choices=EXPORT_FORMATS,
        default="json",
        help_text="`json` puts `export.json` into the archive, a file `partial-import` takes; "
        "`csv` puts a readable CSV of the node's rules.",
    )


class FlowImportJobQuerySerializer(ImportJobQuerySerializer):
    """Query of `POST /api/graphs/import-jobs/`: the import settings, as the `import/` form has them."""

    preserve_uuids = serializers.BooleanField(default=False)
    replace_existing = serializers.BooleanField(default=False)
    import_labels = serializers.BooleanField(default=True)

    def validate(self, attrs):
        attrs = super().validate(attrs)
        if attrs["replace_existing"] and not attrs["preserve_uuids"]:
            raise serializers.ValidationError(
                {"replace_existing": "replace_existing=True requires preserve_uuids=True."}
            )
        return attrs
