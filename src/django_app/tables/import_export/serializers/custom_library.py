"""A custom library as it travels in an export archive.

The library lives in the sandbox service and only its binding lives here, so there
is no model to serialize against. An entry names the library and the versions the
archive carries; each version's wheel is an archive member at `file`.
"""

from rest_framework import serializers


class CustomLibraryVersionImportSerializer(serializers.Serializer):
    version = serializers.CharField()
    file = serializers.CharField()


class CustomLibraryImportSerializer(serializers.Serializer):
    name = serializers.CharField()
    versions = CustomLibraryVersionImportSerializer(many=True, allow_empty=False)
