from rest_framework import serializers


class UserRefSerializer(serializers.Serializer):
    """A person as the admin pages name them."""

    id = serializers.IntegerField()
    email = serializers.EmailField()


class MarketSourceRefSerializer(serializers.Serializer):
    """The market source a package came from, or a plugin was installed from.

    `id` and `name` are null once the source has been removed; `url` is kept.
    """

    id = serializers.IntegerField(allow_null=True)
    name = serializers.CharField(allow_null=True)
    url = serializers.CharField()


def market_source_ref(row) -> dict | None:
    """`MarketSourceRefSerializer`'s data for a `Plugin` or `PluginPackage` (its `market_source`
    selected with it); None for one that came from an upload."""
    if row.market_source_url is None:
        return None
    source = row.market_source
    return {
        "id": source.pk if source is not None else None,
        "name": source.name if source is not None else None,
        "url": row.market_source_url,
    }


class DeclaredSourceSerializer(serializers.Serializer):
    """The repository and commit a developer says they built an uploaded package from.

    Declared by the developer, not verified: the market never fetched or built it.
    """

    repository = serializers.CharField(
        help_text="The repository the developer names. Declared by the developer, not verified."
    )
    commit = serializers.CharField(
        help_text="The commit the developer names. Declared by the developer, not verified."
    )


# What a release lets a plugin do, as the Store's release and the organization's installed
# release both show it.


class StoreActionSerializer(serializers.Serializer):
    code = serializers.CharField()
    label = serializers.CharField()


class StoreAccessSerializer(serializers.Serializer):
    resource_type = serializers.CharField()
    resource_label = serializers.CharField()
    actions = StoreActionSerializer(many=True)
    reason = serializers.CharField()


class StoreOutboundHostSerializer(serializers.Serializer):
    host = serializers.CharField()
    reason = serializers.CharField()


class StoreWarningSerializer(serializers.Serializer):
    code = serializers.CharField()
    message = serializers.CharField()
