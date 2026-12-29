from import_export.serializers import ImportJobQuerySerializer


class CollectionImportJobQuerySerializer(ImportJobQuerySerializer):
    """Query of `POST /api/source-collections/import-jobs/`: only the file name."""
