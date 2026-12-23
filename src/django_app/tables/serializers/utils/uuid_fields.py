from rest_framework import serializers


class StrictUUIDField(serializers.UUIDField):
    """UUIDField that accepts strings only; DRF would also take an integer as a uuid."""

    def to_internal_value(self, data):
        if not isinstance(data, str):
            self.fail("invalid")
        return super().to_internal_value(data)
