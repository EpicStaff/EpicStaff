"""Market sources, and the request that installs from the Store, as the SuperAdmin's pages show
them.

A key's fingerprint is always computed from the key through the SDK, never stored, so the
fingerprint EpicStaff shows is the one `epicstaff-plugin` prints.
"""

from django.utils import timezone
from drf_spectacular.utils import extend_schema_field
from epicstaff_plugin.contracts.manifest import Identifier, Version
from epicstaff_plugin.contracts.market import PUBLIC_KEY_PATTERN
from epicstaff_plugin.market_signing import MAX_PROBLEMS_PER_ENTRY
from epicstaff_plugin.signing import PublicKey, SignatureFormatError
from pydantic import TypeAdapter, ValidationError
from rest_framework import serializers

from plugins.market.market_internal_ca import (
    MAX_CA_CERTIFICATES,
    MAX_CA_CERTIFICATES_BYTES,
    ca_certificate_facts,
)
from plugins.market.market_read_token import READ_TOKEN_RULE, ReadToken
from plugins.market.market_sync_schedule import LOST_SYNC_AFTER
from plugins.models import (
    MarketFailureCode,
    MarketSyncActivity,
    MarketSyncStatus,
    MarketUpdatePolicy,
)
from plugins.models.market import MAX_STORED_SKIPPED_ENTRIES
from plugins.serializers.common import UserRefSerializer


class ReadTokenField(serializers.CharField):
    """A private market's read token, accepted as a `ReadToken`; never written back.

    Every refusal has a fixed message, so the value given is never echoed in an error.
    """

    default_error_messages = {"invalid_token": READ_TOKEN_RULE}

    def __init__(self, **kwargs):
        super().__init__(write_only=True, style={"input_type": "password"}, **kwargs)

    def to_internal_value(self, data) -> ReadToken:
        try:
            return ReadToken(super().to_internal_value(data))
        except ValueError:
            self.fail("invalid_token")


class InternalCaCertificatesField(serializers.CharField):
    """A PEM bundle of CA certificates, as text. The service checks it
    (`market_internal_ca_invalid`), so the refusal names the field in `errors`."""

    def __init__(self, **kwargs):
        super().__init__(
            allow_null=True,
            trim_whitespace=False,
            help_text=(
                "PEM text of the CA certificates that sign an internal-network market's "
                f"certificate: at most {MAX_CA_CERTIFICATES} CA certificates (basicConstraints "
                f"CA:TRUE, not expired) and {MAX_CA_CERTIFICATES_BYTES // 1024} KiB, nothing "
                "else. Trusted on top of the public roots for this source alone. Allowed only "
                "with `internal_network`; null removes them."
            ),
            **kwargs,
        )


_INTERNAL_NETWORK_HELP = (
    "The market is on the internal network: it may be at a private, shared (100.64.0.0/10) or "
    "unique-local address. Needs PLUGINS_MARKET_INTERNAL_NETWORKS_ENABLED on the server."
)
_INCLUDE_BETA_HELP = (
    "The source offers its beta versions: the Store lists and installs them (marked beta), and "
    "the update offer considers them. Automatic updates still install stable versions only. "
    "Turning it off leaves an installed beta running; a later stable version is offered as its "
    "update."
)


class _InternalNetworkRequestSerializer(serializers.Serializer):
    internal_network = serializers.BooleanField(default=False, help_text=_INTERNAL_NETWORK_HELP)
    # Certificates without `internal_network` are refused by the service
    # (`market_internal_ca_refused`).
    internal_ca_certificates = InternalCaCertificatesField(required=False)


class MarketPreviewRequestSerializer(_InternalNetworkRequestSerializer):
    url = serializers.CharField(help_text="The market's address; `https://` only.")
    read_token = ReadTokenField(
        required=False,
        help_text="A private market's read token; sent with the request, never stored. "
        + READ_TOKEN_RULE,
    )


def _public_key(value: str) -> PublicKey:
    try:
        return PublicKey.from_text(value)
    except SignatureFormatError as error:
        raise serializers.ValidationError(f"Not a minisign public key: {error}.") from None


class MarketSourceCreateSerializer(_InternalNetworkRequestSerializer):
    url = serializers.CharField(help_text="The address the preview read.")
    public_key = serializers.RegexField(
        PUBLIC_KEY_PATTERN, help_text="The minisign public key the preview showed, unchanged."
    )
    read_token = ReadTokenField(
        required=False,
        help_text="A private market's read token; stored encrypted and sent with every request "
        "to the market. " + READ_TOKEN_RULE,
    )

    def validate_public_key(self, value: str) -> PublicKey:
        return _public_key(value)


class MarketReadTokenSerializer(serializers.Serializer):
    read_token = ReadTokenField(
        help_text="The market's read token, replacing any stored. " + READ_TOKEN_RULE
    )


class MarketKeyConfirmSerializer(serializers.Serializer):
    public_key = serializers.RegexField(
        PUBLIC_KEY_PATTERN,
        help_text="The proposed key's minisign public key, as `proposed_keys` shows it.",
    )

    def validate_public_key(self, value: str) -> PublicKey:
        return _public_key(value)


class MarketSigningKeySerializer(serializers.Serializer):
    """A `PublicKey`: its id, its one-line form and its fingerprint."""

    key_id = serializers.CharField(source="display_id")
    public_key = serializers.SerializerMethodField()
    fingerprint = serializers.CharField(
        help_text="`SHA256:<unpadded base64>` over the decoded key."
    )

    def get_public_key(self, key: PublicKey) -> str:
        return key.to_text()


class MarketListedKeySerializer(serializers.Serializer):
    """A key market.json lists (`MarketSigningKey`), with its fingerprint."""

    key_id = serializers.CharField()
    public_key = serializers.CharField()
    fingerprint = serializers.SerializerMethodField()
    status = serializers.ChoiceField(
        choices=["active", "retiring"],
        help_text="`retiring`: the key the market is replacing, which signs until its rotation "
        "finishes; `active`: the market's current key.",
    )

    def get_fingerprint(self, key) -> str:
        return key.parsed_public_key.fingerprint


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
    signing_keys = MarketListedKeySerializer(
        source="market.signing_keys",
        many=True,
        help_text="Every key market.json lists. Adding the source records each one other than "
        "`signing_key` as proposed, for a Superadmin to confirm.",
    )


class MarketPinnedKeySerializer(serializers.Serializer):
    """A pinned `MarketSourceKey`, loaded with its source (`with_admin_details`)."""

    key_id = serializers.CharField()
    fingerprint = serializers.SerializerMethodField()
    pinned_at = serializers.DateTimeField()
    market_status = serializers.SerializerMethodField(
        help_text="What the source's stored market.json says of the key: `active`, `retiring` "
        "(the market is replacing it), or null when it no longer lists it (until a sync retires "
        "it)."
    )

    def get_fingerprint(self, key) -> str:
        return PublicKey.from_text(key.public_key).fingerprint

    def get_market_status(self, key) -> str | None:
        return key.source.listed_key_status(key.public_key)


class MarketProposedKeySerializer(serializers.Serializer):
    """A `proposed` `MarketSourceKey`: listed by the market, not trusted until confirmed."""

    key_id = serializers.CharField()
    public_key = serializers.CharField(help_text="Echo it to confirm the key.")
    fingerprint = serializers.SerializerMethodField()
    proposed_at = serializers.DateTimeField()
    endorsed_by_key_id = serializers.CharField(
        help_text="The pinned key that signed the market.json announcing this key."
    )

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
    activity = serializers.ChoiceField(
        choices=MarketSyncActivity.choices,
        source="sync_activity",
        help_text="`queued`: a sync waits for the background worker; `running`: it is syncing; "
        "`idle`: neither. Sync now is refused (answered without queuing) unless `idle`.",
    )
    next_scheduled_at = serializers.DateTimeField(
        source="next_sync_at",
        allow_null=True,
        help_text="When the schedule syncs the source next; null: as soon as it can.",
    )
    overdue = serializers.SerializerMethodField(
        help_text=f"The scheduled sync is more than {int(LOST_SYNC_AFTER.total_seconds() // 60)} "
        "minutes late while nothing is queued: the scheduler (manager) or the sync worker is not "
        "running."
    )
    stale = serializers.SerializerMethodField(
        help_text="The last accepted index.json has expired: plugins stay listed, installs and "
        "updates from the source are refused until a sync brings a current one."
    )
    index_expires_at = serializers.DateTimeField(
        allow_null=True, help_text="When the last accepted index.json expires."
    )

    def get_overdue(self, source) -> bool:
        return (
            source.sync_activity == MarketSyncActivity.IDLE
            and source.next_sync_at is not None
            and source.next_sync_at < timezone.now() - LOST_SYNC_AFTER
        )

    def get_stale(self, source) -> bool:
        return source.index_expired(timezone.now())


class MarketSourceReadTokenSerializer(serializers.Serializer):
    """Whether a source has a read token: never the token or its ciphertext."""

    configured = serializers.BooleanField(source="read_token_configured")
    tail = serializers.CharField(
        source="read_token_tail", allow_null=True, help_text="The token's last 4 characters."
    )
    set_at = serializers.DateTimeField(source="read_token_set_at", allow_null=True)


class MarketCaCertificateSerializer(serializers.Serializer):
    """A stored CA certificate, as `CaCertificateFacts`: never its PEM."""

    fingerprint_sha256 = serializers.CharField(help_text="SHA-256 of the DER form, in hex.")
    subject = serializers.CharField(help_text="The subject, in RFC 4514 form.")
    expires_at = serializers.DateTimeField()


class MarketSourceSerializer(serializers.Serializer):
    """A source loaded with `MarketSource.objects.with_admin_details()`."""

    id = serializers.IntegerField()
    url = serializers.CharField(source="base_url")
    name = serializers.CharField()
    description = serializers.CharField(allow_null=True)
    homepage = serializers.CharField(allow_null=True)
    access = serializers.ChoiceField(
        choices=["public", "token"],
        help_text="What the source's stored market.json says: `token`, the market needs a read "
        "token.",
    )
    read_token = MarketSourceReadTokenSerializer(source="*")
    pinned_keys = MarketPinnedKeySerializer(source="pinned_key_list", many=True)
    proposed_keys = MarketProposedKeySerializer(
        source="proposed_key_list",
        many=True,
        help_text="Keys the market lists that the source does not trust yet; each waits for a "
        "Superadmin's confirmation.",
    )
    sync = MarketSourceSyncSerializer(source="*")
    listing_count = serializers.IntegerField(
        help_text="How many of the source's plugins the store shows: listed, with a version on "
        "a channel the source offers."
    )
    update_policy = serializers.ChoiceField(
        choices=MarketUpdatePolicy.choices,
        help_text="`manual`: a newer release waits for a Superadmin's review. `automatic`: the "
        "sync installs it when it brings nothing new to approve.",
    )
    include_beta = serializers.BooleanField(help_text=_INCLUDE_BETA_HELP)
    internal_network = serializers.BooleanField(help_text=_INTERNAL_NETWORK_HELP)
    internal_ca_certificates = serializers.SerializerMethodField(
        help_text="The source's own CA certificates; empty without any."
    )
    created_at = serializers.DateTimeField()
    created_by = UserRefSerializer(allow_null=True)

    @extend_schema_field(MarketCaCertificateSerializer(many=True))
    def get_internal_ca_certificates(self, source) -> list[dict]:
        return MarketCaCertificateSerializer(
            ca_certificate_facts(source.internal_ca_certificates), many=True
        ).data


class MarketSourceUpdateSerializer(serializers.Serializer):
    """What a Superadmin may change on a source, each field optional: its update policy, from
    the next sync on; whether it offers beta versions, at once; whether it is on the internal
    network; its CA certificates."""

    update_policy = serializers.ChoiceField(choices=MarketUpdatePolicy.choices, required=False)
    include_beta = serializers.BooleanField(required=False, help_text=_INCLUDE_BETA_HELP)
    internal_network = serializers.BooleanField(
        required=False,
        help_text=_INTERNAL_NETWORK_HELP + " false removes the CA certificates too.",
    )
    internal_ca_certificates = InternalCaCertificatesField(required=False)

    def validate(self, attrs: dict) -> dict:
        if not attrs:
            raise serializers.ValidationError(
                "Give update_policy, include_beta, internal_network or internal_ca_certificates."
            )
        return attrs


_IDENTIFIER = TypeAdapter(Identifier)
_VERSION = TypeAdapter(Version)


class StoreInstallRequestSerializer(serializers.Serializer):
    """Which release to install: the source, the plugin and the version the Store showed."""

    source_id = serializers.IntegerField(min_value=1)
    plugin_identifier = serializers.CharField(
        max_length=32, help_text="The plugin's identifier, by the manifest's rule."
    )
    version = serializers.CharField(
        max_length=64,
        help_text=(
            "A version the listing offers on a channel this source offers "
            "(stable, or beta when the source is opted in), in SemVer 2.0 form."
        ),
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
