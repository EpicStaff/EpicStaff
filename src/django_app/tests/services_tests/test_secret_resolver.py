import pytest
from foundation.cryptographer import DecryptDataError
from pydantic import BaseModel

from tables.models import Secret
from rbac.models import Organization
from tables.services.secrets import (
    SecretDecryptionError,
    SecretResolutionError,
    secret_encryption,
    secret_resolver,
    secret_service,
)
from src.shared.models import (
    EmbedderConfigData,
    EmbedderData,
    KnowledgeNodeData,
    LLMConfigData,
    LLMData,
    PythonCodeData,
    RealtimeAgentChatData,
)
from tables.services.secrets.secret_resolver import extract_secret_marker_names
from tests.sealed_values import (
    SECRET_MARKER_RE,
    open_sealed,
    open_sealed_headers,
    open_sealed_values,
)


@pytest.fixture
def org(db):
    return Organization.objects.create(name="Org SecretResolver")


@pytest.fixture
def other_org(db):
    return Organization.objects.create(name="Org SecretResolver Other")


@pytest.mark.django_db
class TestResolveById:
    def test_returns_exact_plaintext(self, org):
        secret = secret_service.create(
            text="sk-resolver-plaintext-1234", org=org, name="resolver-happy"
        )
        assert (
            secret_resolver.resolve(secret_id=secret.pk, org_id=org.id)
            == "sk-resolver-plaintext-1234"
        )

    def test_missing_row_raises(self, org):
        secret = secret_service.create(text="sk-doomed", org=org, name="resolver-gone")
        secret_id = secret.pk
        secret.delete()

        with pytest.raises(SecretResolutionError):
            secret_resolver.resolve(secret_id=secret_id, org_id=org.id)

    def test_corrupt_ciphertext_raises_resolution_error_and_never_names_the_value(self, org):
        secret = secret_service.create(
            text="sk-must-not-appear", org=org, name="resolver-msg"
        )
        Secret.objects.filter(pk=secret.pk).update(value="not-valid-fernet")

        # The caller sees one exception type regardless of the underlying cause.
        with pytest.raises(SecretResolutionError) as exc:
            secret_resolver.resolve(
                secret_id=secret.pk, org_id=org.id, context="LLMConfigData.api_key"
            )

        message = str(exc.value)
        assert "LLMConfigData.api_key" in message
        assert "sk-must-not-appear" not in message


@pytest.mark.django_db
class TestResolveSealed:
    """Values leaving django_app are sealed with the transport key: never the plaintext,
    opened by the consumers' transport key, and never by the at-rest key."""

    def test_sealed_value_is_not_the_plaintext_and_opens_with_the_transport_key(self, org):
        secret = secret_service.create(text="sk-sealed-1234", org=org, name="sealed-happy")

        sealed = secret_resolver.resolve_sealed(secret_id=secret.pk, org_id=org.id)

        assert "sk-sealed-1234" not in sealed
        assert open_sealed(sealed) == "sk-sealed-1234"

    def test_sealed_value_does_not_open_with_the_at_rest_key(self, org):
        secret = secret_service.create(text="sk-domain", org=org, name="sealed-domain")

        sealed = secret_resolver.resolve_sealed(secret_id=secret.pk, org_id=org.id)

        with pytest.raises(SecretDecryptionError):
            secret_encryption.decrypt(encryptedtext=sealed)

    def test_stored_value_does_not_open_with_the_transport_key(self, org):
        secret = secret_service.create(text="sk-stored", org=org, name="sealed-stored")

        with pytest.raises(DecryptDataError):
            open_sealed(Secret.objects.get(pk=secret.pk).value)

    def test_foreign_org_secret_is_not_resolvable(self, org, other_org):
        secret = secret_service.create(text="sk-other-sealed", org=other_org, name="sealed-x")

        with pytest.raises(SecretResolutionError):
            secret_resolver.resolve_sealed(secret_id=secret.pk, org_id=org.id)


@pytest.mark.django_db
def test_resolve_named_sealed_seals_every_value(org):
    secret_service.create(text="sk-one", org=org, name="SEALED_ONE")
    secret_service.create(text="sk-two", org=org, name="SEALED_TWO")

    sealed = secret_resolver.resolve_named_sealed(
        names=["SEALED_ONE", "SEALED_TWO"], org_id=org.id
    )

    assert "sk-one" not in sealed.values()
    assert "sk-two" not in sealed.values()
    assert open_sealed_values(sealed) == {"SEALED_ONE": "sk-one", "SEALED_TWO": "sk-two"}


@pytest.mark.django_db
class TestResolvePayload:
    def test_fills_nested_slots_across_lists_and_dicts_and_leaves_input_clean(self, org):
        llm_secret = secret_service.create(
            text="sk-llm-nested", org=org, name="payload-llm"
        )
        embed_secret = secret_service.create(
            text="sk-embed-nested", org=org, name="payload-embed"
        )
        dict_secret = secret_service.create(text="sk-in-dict", org=org, name="payload-dict")

        class Holder(BaseModel):
            llms: list[LLMData] = []
            embedder: EmbedderData | None = None
            by_name: dict[str, LLMConfigData] = {}

        payload = Holder(
            llms=[
                LLMData(
                    provider="openai",
                    config=LLMConfigData(
                        model="gpt-4o", api_key_secret_id=llm_secret.pk
                    ),
                )
            ],
            embedder=EmbedderData(
                provider="openai",
                config=EmbedderConfigData(
                    model="text-embedding-3-small",
                    api_key_secret_id=embed_secret.pk,
                ),
            ),
            by_name={"a": LLMConfigData(model="gpt-4o", api_key_secret_id=dict_secret.pk)},
        )

        resolved = secret_resolver.resolve_payload(payload=payload, org_id=org.id)

        assert open_sealed(resolved.llms[0].config.api_key) == "sk-llm-nested"
        assert open_sealed(resolved.embedder.config.api_key) == "sk-embed-nested"
        assert open_sealed(resolved.by_name["a"].api_key) == "sk-in-dict"

        # Resolution happens on a copy: the caller's object must not have been touched.
        assert payload.llms[0].config.api_key is None
        assert payload.embedder.config.api_key is None
        assert payload.by_name["a"].api_key is None

    def test_null_carrier_leaves_slot_none(self, org):
        resolved = secret_resolver.resolve_payload(
            payload=LLMConfigData(model="gpt-4o"), org_id=org.id
        )
        assert resolved.api_key is None

    def test_unresolvable_carrier_raises_with_locating_context(self, org):
        secret = secret_service.create(text="sk-x", org=org, name="payload-doomed")
        secret_id = secret.pk
        secret.delete()

        with pytest.raises(SecretResolutionError) as exc:
            secret_resolver.resolve_payload(
                payload=LLMConfigData(model="gpt-4o", api_key_secret_id=secret_id),
                org_id=org.id,
            )

        assert "LLMConfigData.api_key" in str(exc.value)

    def test_dump_of_resolved_payload_omits_the_carrier_and_the_plaintext(self, org):
        secret = secret_service.create(text="sk-dump", org=org, name="payload-dump")
        resolved = secret_resolver.resolve_payload(
            payload=LLMConfigData(model="gpt-4o", api_key_secret_id=secret.pk),
            org_id=org.id,
        )

        dumped = resolved.model_dump_json()
        assert resolved.api_key in dumped
        assert "sk-dump" not in dumped
        assert "api_key_secret_id" not in dumped


@pytest.mark.django_db
class TestOrgScopedResolution:
    """Resolution is where plaintext is produced, so it applies the tenant check itself:
    write-time serializer checks are bypassed by some live paths."""

    def test_foreign_org_secret_is_not_resolvable(self, org, other_org):
        secret = secret_service.create(
            text="sk-belongs-to-other", org=other_org, name="foreign"
        )

        with pytest.raises(SecretResolutionError):
            secret_resolver.resolve(secret_id=secret.pk, org_id=org.id)

    def test_foreign_org_message_is_identical_to_a_missing_row(self, org, other_org):
        """A foreign secret and a nonexistent one must be indistinguishable, so
        existence in another org never leaks."""
        foreign = secret_service.create(
            text="sk-foreign", org=other_org, name="foreign-msg"
        )
        foreign_id = foreign.pk

        with pytest.raises(SecretResolutionError) as foreign_exc:
            secret_resolver.resolve(
                secret_id=foreign_id, org_id=org.id, context="LLMConfigData.api_key"
            )

        foreign.delete()
        with pytest.raises(SecretResolutionError) as missing_exc:
            secret_resolver.resolve(
                secret_id=foreign_id, org_id=org.id, context="LLMConfigData.api_key"
            )

        assert str(foreign_exc.value) == str(missing_exc.value)

    def test_resolve_payload_rejects_a_foreign_org_carrier(self, org, other_org):
        secret = secret_service.create(
            text="sk-foreign-payload", org=other_org, name="foreign-payload"
        )

        with pytest.raises(SecretResolutionError):
            secret_resolver.resolve_payload(
                payload=LLMConfigData(model="gpt-4o", api_key_secret_id=secret.pk),
                org_id=org.id,
            )

    @pytest.mark.parametrize(
        "call",
        [
            lambda secret: secret_resolver.resolve(secret_id=secret.pk),
            lambda secret: secret_resolver.resolve_payload(
                payload=LLMConfigData(model="gpt-4o", api_key_secret_id=secret.pk)
            ),
            lambda secret: secret_resolver.resolve_named(names=[secret.name]),
            lambda secret: secret_resolver.resolve_sealed(secret_id=secret.pk),
            lambda secret: secret_resolver.resolve_named_sealed(names=[secret.name]),
        ],
        ids=[
            "resolve",
            "resolve_payload",
            "resolve_named",
            "resolve_sealed",
            "resolve_named_sealed",
        ],
    )
    def test_every_lookup_requires_an_org(self, org, call):
        """No caller may opt out of scoping: a default meaning 'skip the check' is how an
        unscoped lookup survives."""
        secret = secret_service.create(text="sk-req", org=org, name="requires-org")

        with pytest.raises(TypeError):
            call(secret)


@pytest.mark.django_db
class TestResolveNamed:
    """Resolution is by NAME, because the declaration is a string literal in the
    node's own code."""

    def test_returns_name_to_plaintext(self, org):
        secret_service.create(text="sk-one", org=org, name="STRIPE_KEY")
        secret_service.create(text="sk-two", org=org, name="SLACK_TOKEN")

        resolved = secret_resolver.resolve_named(
            names=["STRIPE_KEY", "SLACK_TOKEN"], org_id=org.id
        )

        assert resolved == {"STRIPE_KEY": "sk-one", "SLACK_TOKEN": "sk-two"}

    def test_unknown_and_deleted_names_are_omitted_not_raised(self, org):
        """The name comes from a string literal in user code, so a typo must not
        stop the whole flow from starting; the sandbox fails at the get_secret() call."""
        secret_service.create(text="sk-real", org=org, name="REAL")
        secret_service.create(text="sk-gone", org=org, name="NAMED_GONE").delete()

        resolved = secret_resolver.resolve_named(
            names=["REAL", "TYPOED", "NAMED_GONE"], org_id=org.id
        )

        assert resolved == {"REAL": "sk-real"}

    def test_corrupt_ciphertext_still_raises(self, org):
        """A row that exists but will not decrypt is an infrastructure fault, not
        a user typo, so it fails loudly rather than being silently omitted."""
        secret = secret_service.create(text="sk-fine", org=org, name="NAMED_CORRUPT")
        Secret.objects.filter(pk=secret.pk).update(value="not-valid-fernet")

        with pytest.raises(SecretResolutionError):
            secret_resolver.resolve_named(names=["NAMED_CORRUPT"], org_id=org.id)

    def test_another_orgs_name_is_not_resolvable(self, org, other_org):
        secret_service.create(
            text="sk-foreign-named", org=other_org, name="SHARED_NAME"
        )

        assert secret_resolver.resolve_named(names=["SHARED_NAME"], org_id=org.id) == {}

    def test_same_name_in_two_orgs_resolves_to_each_own_value(self, org, other_org):
        secret_service.create(text="sk-mine", org=org, name="SHARED_NAME")
        secret_service.create(text="sk-theirs", org=other_org, name="SHARED_NAME")

        assert secret_resolver.resolve_named(names=["SHARED_NAME"], org_id=org.id) == {
            "SHARED_NAME": "sk-mine"
        }
        assert secret_resolver.resolve_named(
            names=["SHARED_NAME"], org_id=other_org.id
        ) == {"SHARED_NAME": "sk-theirs"}

    def test_resolve_payload_fills_the_reserved_pair(self, org):
        secret_service.create(text="sk-node", org=org, name="NODE_KEY")
        payload = PythonCodeData(
            venv_name="default",
            code='def main(): return get_secret("NODE_KEY")',
            entrypoint="main",
            secret_names=["NODE_KEY"],
        )

        resolved = secret_resolver.resolve_payload(payload=payload, org_id=org.id)

        assert open_sealed_values(resolved.secrets) == {"NODE_KEY": "sk-node"}
        # The input object is what gets persisted — it must not have been touched.
        assert payload.secrets == {}


@pytest.mark.django_db
class TestResolveHeaderMarkers:
    """`epicstaff_secret(<name>)` markers inside header fields are sealed for transport
    on the payload copy only; the caller's original keeps the markers."""

    def test_markers_are_sealed_in_place_and_the_input_keeps_them(self, org):
        secret_service.create(text="sk-hdr", org=org, name="AZURE_KEY")
        secret_service.create(text="tok-123", org=org, name="BEARER")
        headers = {
            "api-key": "epicstaff_secret(AZURE_KEY)",
            "Authorization": "Bearer epicstaff_secret(BEARER)",
            "B": "x epicstaff_secret(BEARER) epicstaff_secret(AZURE_KEY)",
            "X-Trace": "plain-value",
        }
        payload = LLMConfigData(model="gpt-4o", extra_headers=headers)

        resolved = secret_resolver.resolve_payload(payload=payload, org_id=org.id)

        assert open_sealed_headers(resolved.extra_headers) == {
            "api-key": "sk-hdr",
            "Authorization": "Bearer tok-123",
            "B": "x tok-123 sk-hdr",
            "X-Trace": "plain-value",
        }
        assert payload.extra_headers == headers


@pytest.mark.django_db
class TestResolveSuffixedHeaderFields:
    """Every field whose name ends with `extra_headers` resolves its markers, so
    the RAG header carriers next to the RAG api keys need no registration."""

    def test_knowledge_node_embedder_and_llm_headers_resolve(self, org):
        secret_service.create(text="emb-plain", org=org, name="EMB_HDR")
        secret_service.create(text="llm-plain", org=org, name="LLM_HDR")
        payload = KnowledgeNodeData(
            node_name="knowledge",
            query="q",
            input_map={},
            embedder_extra_headers={"X-Emb": "epicstaff_secret(EMB_HDR)"},
            llm_extra_headers={"X-Llm": "Bearer epicstaff_secret(LLM_HDR)"},
        )

        resolved = secret_resolver.resolve_payload(payload=payload, org_id=org.id)

        assert open_sealed_headers(resolved.embedder_extra_headers) == {"X-Emb": "emb-plain"}
        assert open_sealed_headers(resolved.llm_extra_headers) == {"X-Llm": "Bearer llm-plain"}
        assert payload.embedder_extra_headers == {"X-Emb": "epicstaff_secret(EMB_HDR)"}

    def test_realtime_rag_headers_resolve(self, org):
        secret_service.create(text="rt-emb-plain", org=org, name="RT_EMB_HDR")
        payload = RealtimeAgentChatData(
            role="r",
            goal="g",
            backstory="b",
            org_id=org.id,
            knowledge_collection_id=None,
            rt_model_name="m",
            temperature=None,
            memory=False,
            connection_key="k",
            wake_word=None,
            stop_prompt=None,
            language=None,
            voice_recognition_prompt=None,
            voice="alloy",
            rag_embedder_extra_headers={"X-Emb": "epicstaff_secret(RT_EMB_HDR)"},
        )

        resolved = secret_resolver.resolve_payload(payload=payload, org_id=org.id)

        assert open_sealed_headers(resolved.rag_embedder_extra_headers) == {"X-Emb": "rt-emb-plain"}


@pytest.mark.django_db
def test_resolve_header_markers_seals_inside_the_marker_syntax_on_a_copy(org):
    """The public entry point used where there is no payload model to walk."""
    secret_service.create(text="tok-sealed", org=org, name="SEALED_HDR")
    headers = {"Authorization": "Bearer epicstaff_secret(SEALED_HDR) v2", "X-Trace": "t"}

    resolved = secret_resolver.resolve_header_markers(headers=headers, org_id=org.id)

    value = resolved["Authorization"]
    assert value.startswith("Bearer epicstaff_secret(")
    assert value.endswith(") v2")
    assert "tok-sealed" not in value
    assert "SEALED_HDR" not in value
    [content] = SECRET_MARKER_RE.findall(value)
    assert open_sealed(content) == "tok-sealed"
    assert resolved["X-Trace"] == "t"
    assert headers == {"Authorization": "Bearer epicstaff_secret(SEALED_HDR) v2", "X-Trace": "t"}


@pytest.mark.parametrize(
    "headers",
    [None, {"A": 1}, "epicstaff_secret(ONE)"],
    ids=["none", "non-string-value", "not-a-dict"],
)
def test_extract_secret_marker_names_ignores_what_is_not_a_header_dict(headers):
    assert extract_secret_marker_names(headers) == set()
