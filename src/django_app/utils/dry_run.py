from rest_framework import serializers


class DryRunQuerySerializer(serializers.Serializer):
    """Reads a delete's `?dry_run` strictly, so a value it does not recognise never runs the real delete."""

    dry_run = serializers.BooleanField(
        default=False,
        help_text=(
            "Preview only: report what would be deleted, without deleting anything. "
            "A blank or repeated `dry_run` is rejected with 400."
        ),
    )

    def to_internal_value(self, data):
        # A QueryDict reads a blank `?dry_run` as absent and a repeated one as its
        # last value; either would turn the caller's preview into a real delete.
        values = data.getlist("dry_run")
        if len(values) > 1 or values == [""]:
            raise serializers.ValidationError({"dry_run": ["Pass dry_run once, as true or false."]})
        return super().to_internal_value(data)
