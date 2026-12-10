"""The market fixtures es-marketplace vendors (fixtures/market/, made by its regenerate.py) say
what the SDK says: each index is accepted or refused by both the models and the published schema,
and the key proof is the one the SDK signs and verifies with its public key."""

import json
from pathlib import Path

import jsonschema
import pytest
from pydantic import ValidationError

from plugin_fixtures import MINISIGN_FIXTURES, REPO_ROOT
from epicstaff_plugin.contracts.market import MarketIndex
from epicstaff_plugin.signing import (
    PublicKey,
    SecretKey,
    SignatureFile,
    parse_key_proof_challenge,
    sign_key_proof,
)

MARKET_FIXTURES = Path(__file__).resolve().parent / "fixtures" / "market"
INDEX_SCHEMA = jsonschema.Draft202012Validator(
    json.loads((REPO_ROOT / "docs" / "plugins" / "reference" / "market" / "index.schema.json").read_text())
)


def _fixture(name):
    return json.loads((MARKET_FIXTURES / name).read_text(encoding="utf-8"))


def test_the_valid_index_lists_every_kind_of_build():
    document = _fixture("index-build.json")

    index = MarketIndex.model_validate(document)
    INDEX_SCHEMA.validate(document)
    builds = {
        entry.version: (entry.build.model_dump(mode="json") if entry.build else None, entry.source is not None)
        for entry in index.plugins[0].versions
    }
    assert builds == {
        "1.3.0": (None, False),
        "1.2.0": ({"by": "developer"}, False),
        "1.1.0": (
            {
                "by": "developer",
                "declared_source": {
                    "repository": "https://git.example.com/acme/weather",
                    "commit": "89abcdef0123456789abcdef0123456789abcdef",
                },
            },
            False,
        ),
        "1.0.0": ({"by": "market"}, True),
    }


@pytest.mark.parametrize(
    ("name", "location"),
    [
        ("index-build-developer-with-source.json", ("plugins", 0, "versions", 0)),
        ("index-build-declared-without-developer.json", ("plugins", 0, "versions", 0, "build")),
    ],
)
def test_each_invalid_index_is_refused_by_the_model_and_the_published_schema(name, location):
    document = _fixture(name)

    with pytest.raises(ValidationError) as refused:
        MarketIndex.model_validate(document)
    assert [error["loc"] for error in refused.value.errors()] == [location]
    assert not INDEX_SCHEMA.is_valid(document)


def test_the_key_proof_verifies_with_its_public_key_over_the_challenge_file():
    challenge_bytes = (MARKET_FIXTURES / "key-proof.challenge").read_bytes()
    proof = SignatureFile.from_text((MARKET_FIXTURES / "key-proof.challenge.minisig").read_text())
    public_key = PublicKey.from_text((MARKET_FIXTURES / "key-proof.pub").read_text())

    challenge = parse_key_proof_challenge(challenge_bytes.decode("utf-8"))
    assert challenge.message == challenge_bytes
    assert proof.trusted_comment == challenge_bytes.decode("utf-8").rstrip("\n")
    assert proof.verifies_with(public_key, challenge_bytes)


def test_the_key_proof_is_the_one_the_sdk_signs_with_the_minisign_test_key():
    # Ed25519 is deterministic: a change to how the SDK signs a proof changes these bytes.
    secret_key = SecretKey.from_file_text((MINISIGN_FIXTURES / "minisign.key").read_text())
    challenge = parse_key_proof_challenge((MARKET_FIXTURES / "key-proof.challenge").read_text())

    assert sign_key_proof(challenge, secret_key) == (MARKET_FIXTURES / "key-proof.challenge.minisig").read_text()
    assert (MARKET_FIXTURES / "key-proof.pub").read_text() == (MINISIGN_FIXTURES / "minisign.pub").read_text()


def test_the_index_with_builders_this_protocol_does_not_know_keeps_every_version_as_not_stated():
    document = _fixture("index-build-unknown-builder.json")

    index = MarketIndex.model_validate(document)
    INDEX_SCHEMA.validate(document)
    assert [(entry.version, entry.build, entry.source is not None) for entry in index.plugins[0].versions] == [
        ("1.1.0", None, False),
        ("1.0.0", None, True),
    ]
