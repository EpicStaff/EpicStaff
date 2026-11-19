"""Market sources and the plugin store, as the SuperAdmin's pages show them.

A key's fingerprint is always computed from the key through the SDK, never stored, so the
fingerprint EpicStaff shows is the one `epicstaff-plugin` prints.
"""

from drf_spectacular.utils import extend_schema_field
from epicstaff_plugin.contracts.manifest import Identifier, Version
from epicstaff_plugin.contracts.market import PUBLIC_KEY_PATTERN
from epicstaff_plugin.market_signing import MAX_PROBLEMS_PER_ENTRY
from epicstaff_plugin.signing import PublicKey, SignatureFormatError
from pydantic import TypeAdapter, ValidationError
from rest_framework import serializers

from plugins.models import MarketFailureCode, MarketSyncStatus, PluginState
from plugins.models.market import MAX_STORED_SKIPPED_ENTRIES
from plugins.serializers.common import UserRefSerializer


class MarketPreviewRequestSerializer(serializers.Serializer):
    url = serializers.CharField(help_text="The market's address; `https://` only.")


class MarketSourceCreateSerializer(serializers.Serializer):
    url = serializers.CharField(help_text="The address the preview read.")
    public_key = serializers.RegexField(
        PUBLIC_KEY_PATTERN, help_text="The minisign public key the preview showed, unchanged."
    )

    def validate_public_key(self, value: str) -> PublicKey:
        try:
            return PublicKey.from_text(value)
        except SignatureFormatError as error:
            raise serializers.ValidationError(f"Not a minisign public key: {error}.") from None


class MarketSigningKeySerializer(serializers.Serializer):
    """A `PublicKey`: its id, its one-line form and its fingerprint."""

    key_id = serializers.CharField(source="display_id")
    public_key = serializers.SerializerMethodField()
    fingerprint = serializers.CharField(
        help_text="`SHA256:<unpadded base64>` over the decoded key."
    )

    def get_public_key(self, key: PublicKey) -> str:
        return key.to_text()


class MarketPreviewSerializer(serializers.Serializer):
    """A `MarketPreview`."""

    url = serializers.CharField(source="url.base", help_text="The normalized address to add.")
    name = serializers.CharField(source="market.name")
    description = serializers.CharField(source="market.description", allow_null=True)
    homepage = serializers.CharField(source="market.homepage", allow_null=True)
    contact = serializers.CharField(source="market.contact", allow_null=True)
    access = serializers.ChoiceField(choices=["public", "token"], source="market.access")
    signing_key = MarketSigningKeySerializer(
        help_text="The key that signed market.json; adding the source pins it."
    )


class MarketPinnedKeySerializer(serializers.Serializer):
    key_id = serializers.CharField()
    fingerprint = serializers.SerializerMethodField()
    pinned_at = serializers.DateTimeField()

    def get_fingerprint(self, key) -> str:
        return PublicKey.from_text(key.public_key).fingerprint


class MarketSkippedEntryProblemSerializer(serializers.Serializer):
    loc = serializers.CharField(
        help_text="Where in index.json, e.g. `index.plugins[3].versions[1].platform.hook_api`."
    )
    message = serializers.CharField()


class MarketSkippedEntrySerializer(serializers.Serializer):
    """An index.json entry a sync left out because this EpicStaff cannot read it.

    The text comes from the market, with long values cut: show it as text, never as markup.
    """

    plugin_id = serializers.CharField(
        allow_null=True, help_text="The entry's plugin id; null when it was not readable."
    )
    version = serializers.CharField(
        allow_null=True,
        help_text="The skipped version, for display; null for a whole plugin or when unreadable.",
    )
    whole_plugin = serializers.BooleanField(
        help_text="True: the plugin was left out with every version. False: one version was; "
        "the plugin is still listed."
    )
    problems = MarketSkippedEntryProblemSerializer(
        many=True,
        help_text=f"Why it was left out: at most {MAX_PROBLEMS_PER_ENTRY}, then one "
        "`and <n> more` problem counting the rest.",
    )


class MarketSourceSyncSerializer(serializers.Serializer):
    status = serializers.ChoiceField(choices=MarketSyncStatus.choices, source="sync_status")
    last_attempt_at = serializers.DateTimeField(source="last_sync_attempt_at", allow_null=True)
    last_success_at = serializers.DateTimeField(source="last_sync_success_at", allow_null=True)
    error_code = serializers.ChoiceField(
        choices=MarketFailureCode.choices,
        source="sync_error_code",
        allow_null=True,
        help_text="Set while `status` is `failing`.",
    )
    error_message = serializers.CharField(source="sync_error_message", allow_null=True)
    index_sequence = serializers.IntegerField(
        allow_null=True, help_text="The `sequence` of the last accepted index.json."
    )
    skipped_entry_count = serializers.IntegerField(
        min_value=0,
        help_text="How many index.json entries the last successful sync left out because this "
        "EpicStaff cannot read them (made for a newer EpicStaff, or invalid). A failed sync does "
        "not change it.",
    )
    skipped_entries = MarketSkippedEntrySerializer(
        many=True,
        help_text=f"The first {MAX_STORED_SKIPPED_ENTRIES} entries the last successful sync left "
        "out, in file order; `skipped_entry_count` counts them all. A failed sync does not "
        "change it.",
    )


class MarketSourceSerializer(serializers.Serializer):
    """A source loaded with `MarketSource.objects.with_admin_details()`."""

    id = serializers.IntegerField()
    url = serializers.CharField(source="base_url")
    name = serializers.CharField()
    description = serializers.CharField(allow_null=True)
    homepage = serializers.CharField(allow_null=True)
    pinned_keys = MarketPinnedKeySerializer(source="pinned_key_list", many=True)
    sync = MarketSourceSyncSerializer(source="*")
    listing_count = serializers.IntegerField(
        help_text="How many of the source's plugins the store shows: listed, with a stable version."
    )
    created_at = serializers.DateTimeField()
    created_by = UserRefSerializer(allow_null=True)


class StoreListingSourceSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    name = serializers.CharField()


class StoreListingInstalledSerializer(serializers.Serializer):
    version = serializers.CharField(help_text="The installed (approved) version.")
    market_source_id = serializers.IntegerField(
        allow_null=True,
        help_text="The source the plugin is bound to; null when it was installed from an upload "
        "or its source was removed.",
    )
    state = serializers.ChoiceField(
        choices=PluginState.choices,
        help_text="The plugin's state. `uninstalling`: uninstalled, its data kept until it is "
        "deleted, and it can be reinstalled; `purging`: being deleted. Either way the identifier "
        "is still taken, so it cannot be installed from the Store.",
    )


class StoreListingSerializer(serializers.Serializer):
    """A plugin a source lists, at its highest stable version; a row of
    `MarketListing.objects.store_listings()`."""

    source = StoreListingSourceSerializer()
    plugin_identifier = serializers.CharField()
    name = serializers.CharField()
    summary = serializers.CharField()
    version = serializers.CharField(source="latest_stable_version")
    installed = serializers.SerializerMethodField()

    @extend_schema_field(StoreListingInstalledSerializer(allow_null=True))
    def get_installed(self, listing) -> dict | None:
        """The plugin with this identifier as installed here, from any origin; null unless a
        version of it was approved."""
        if listing.installed_version is None:
            return None
        return {
            "version": listing.installed_version,
            "market_source_id": listing.installed_market_source_id,
            "state": listing.installed_state,
        }


_IDENTIFIER = TypeAdapter(Identifier)
_VERSION = TypeAdapter(Version)


class StoreInstallRequestSerializer(serializers.Serializer):
    """Which release to install: the source, the plugin and the version the Store showed."""

    source_id = serializers.IntegerField(min_value=1)
    plugin_identifier = serializers.CharField(
        max_length=32, help_text="The plugin's identifier, by the manifest's rule."
    )
    version = serializers.CharField(
        max_length=64, help_text="A stable version the listing offers, in SemVer 2.0 form."
    )

    def validate_plugin_identifier(self, value: str) -> str:
        return _manifest_value(_IDENTIFIER, value, "Not a plugin identifier")

    def validate_version(self, value: str) -> str:
        return _manifest_value(_VERSION, value, "Not a SemVer 2.0 version")


def _manifest_value(adapter: TypeAdapter, value: str, problem: str) -> str:
    # The manifest's own types, so the request accepts exactly what a package may declare.
    try:
        return adapter.validate_python(value)
    except ValidationError as error:
        reason = error.errors()[0]["msg"]
        raise serializers.ValidationError(f"{problem}: {reason}.") from None
