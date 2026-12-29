"""Every provider Django offers for embedding configs must be one knowledge can embed with.

Django's model catalog is the only list of embedding providers; knowledge keeps none. For
each provider the catalog offers for embeddings, this builds the knowledge embedder with
dummy values for exactly the connection fields the catalog declares for it, its key sent
under the provider's `main_secret_argument` (a PEM private key for OCI), runs the real
`litellm.aembedding`, and requires that the call got as far as the network: its failure
chain must hold a refused connection (`ConnectionError`, from the `api_base` on loopback
port 9) or a refused name lookup (`socket.gaierror`, from `no_network`, for providers that
call their own hosts). No request leaves the machine.

A provider LiteLLM has no embedding route for (`LiteLLMUnknownProvider`), or whose call
needs a package this service does not install (an `ImportError`), never gets that far.
"""

import json
import socket
from pathlib import Path

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from domain.enums import EmbeddingPurpose
from domain.errors import EmbeddingError
from domain.models import EmbeddingConfig
from infrastructure.naive.embedders import build_embedder
from litellm.exceptions import LiteLLMUnknownProvider

UPDATE_CONTRACT = (
    "Knowledge cannot embed with this provider. Remove `embedding` from its kinds in "
    "src/django_app/ai_models/data/parameter_registry.yaml and regenerate "
    "src/django_app/ai_models/data/catalog.json (make django-model-catalog), or make "
    "src/knowledge_new/infrastructure/naive/embedders run it."
)

CATALOG = json.loads(
    (Path(__file__).parents[3] / "django_app/ai_models/data/catalog.json").read_text()
)
OFFERED = sorted(
    name for name, provider in CATALOG["providers"].items() if "embedding" in provider["kinds"]
)
LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}
# Dummy main secret per LiteLLM argument; any other argument gets "test-key". OCI signs each
# request with its key, so it needs a PEM private key that loads.
DUMMY_MAIN_SECRETS = {
    "oci_key": rsa.generate_private_key(public_exponent=65537, key_size=2048)
    .private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    .decode()
}
# Dummy connection values; a field not listed here gets "test-value".
DUMMY_CONNECTION_VALUES = {
    "api_base": "http://127.0.0.1:9",
    "aws_region_name": "eu-west-1",
    "oci_region": "eu-frankfurt-1",
}


def _a_model_of(provider: str) -> str:
    """A catalog model of the provider, or a typed name for a custom-models provider."""
    return next(iter(CATALOG["models"]["embedding"].get(provider, {})), "custom-embedding-model")


def _dummy_connection(provider: str) -> dict[str, str]:
    """Dummy values for the connection fields the catalog declares for the provider."""
    return {
        field["litellm_argument"]: DUMMY_CONNECTION_VALUES.get(field["litellm_argument"], "test-value")
        for field in CATALOG["providers"][provider]["connection_fields"]
    }


@pytest.fixture
def no_network(monkeypatch):
    """Refuse every name lookup and connection that is not loopback."""
    real_getaddrinfo = socket.getaddrinfo
    real_connect = socket.socket.connect

    def loopback_getaddrinfo(host, *args, **kwargs):
        if host not in LOOPBACK_HOSTS:
            raise socket.gaierror(f"test blocks lookups of {host}")
        return real_getaddrinfo(host, *args, **kwargs)

    def loopback_connect(sock, address):
        if isinstance(address, tuple) and address[0] not in LOOPBACK_HOSTS:
            raise ConnectionRefusedError(f"test blocks connections to {address[0]}")
        return real_connect(sock, address)

    monkeypatch.setattr(socket, "getaddrinfo", loopback_getaddrinfo)
    monkeypatch.setattr(socket.socket, "connect", loopback_connect)


async def _embed_and_capture(embedder) -> BaseException | None:
    """The error behind the embedder's failure, or `None` if it embedded."""
    try:
        await embedder.embed("hi", EmbeddingPurpose.DOCUMENT)
    except EmbeddingError as failure:
        return failure.__cause__
    return None


def _chain(failure: BaseException | None) -> list[BaseException]:
    chain = []
    while failure is not None and failure not in chain:
        chain.append(failure)
        failure = failure.__cause__ or failure.__context__
    return chain


def _reached_the_network(failure: BaseException | None) -> bool:
    return any(isinstance(error, (ConnectionError, socket.gaierror)) for error in _chain(failure))


def _is_unsupported(failure: BaseException | None) -> bool:
    return any(
        isinstance(error, (LiteLLMUnknownProvider, ImportError)) for error in _chain(failure)
    )


async def _embed_with_dummy_access(provider: str) -> BaseException | None:
    main_secret_argument = CATALOG["providers"][provider]["main_secret_argument"]
    embedder = build_embedder(
        provider,
        DUMMY_MAIN_SECRETS.get(main_secret_argument, "test-key"),
        EmbeddingConfig(
            provider=provider,
            model=_a_model_of(provider),
            connection=_dummy_connection(provider),
            main_secret_argument=main_secret_argument,
        ),
    )
    return await _embed_and_capture(embedder)


def test_more_than_the_original_five_providers_are_offered():
    assert {"openai", "gemini", "mistral", "cohere", "together_ai"} < set(OFFERED)


def test_github_copilot_is_never_offered():
    # LiteLLM starts an interactive GitHub device login for it, which a server cannot complete.
    assert "github_copilot" not in OFFERED


@pytest.mark.parametrize("provider", OFFERED)
async def test_every_offered_embedding_provider_gets_as_far_as_the_network(provider, no_network):
    failure = await _embed_with_dummy_access(provider)

    assert _reached_the_network(failure), f"{UPDATE_CONTRACT} Failure: {failure!r}"


async def test_a_provider_litellm_cannot_embed_with_never_reaches_the_network(no_network):
    embedder = build_embedder(
        "no_such_provider",
        "test-key",
        EmbeddingConfig(
            provider="no_such_provider", model="m", connection={"api_base": "http://127.0.0.1:9"}
        ),
    )

    failure = await _embed_and_capture(embedder)

    assert not _reached_the_network(failure)
    assert _is_unsupported(failure)
