"""Signatures on market files: what `read_market_file` and `read_market_self_signed` accept and
refuse, and the key fingerprint shown next to every key id."""

import hashlib
import json
import re
import time
import tracemalloc
import unicodedata

import pytest

from plugin_fixtures import MINISIGN_FIXTURES
from epicstaff_plugin.contracts.market import (
    MAX_INDEX_FILE_BYTES,
    MarketDocument,
    MarketIndex,
    RevocationList,
)
from epicstaff_plugin.market_signing import (
    MarketFileError,
    index_trusted_comment,
    market_trusted_comment,
    read_market_file,
    read_market_self_signed,
    revocations_trusted_comment,
    sign_market_file,
)
from epicstaff_plugin.problems import Problem
from epicstaff_plugin.signing import (
    KeyProofChallenge,
    PublicKey,
    SecretKey,
    SignatureFile,
    generate_secret_key,
    market_key_proof_comment,
    parse_key_proof_challenge,
    sign,
    sign_key_proof,
)

PLATFORM = {"frame_protocol": 1, "gateway_context": 1, "hook_api": 1}
USER_PERMISSIONS = [
    {"action": "read", "description": "Open Weather.", "defaults": {"org_admin": True, "member": True, "viewer": True}}
]


@pytest.fixture
def market_key():
    return generate_secret_key()


def _bytes(document):
    return (json.dumps(document, indent=2) + "\n").encode("utf-8")


_LEFT_OUT = object()


def _with_protocol(protocol, document):
    return document if protocol is _LEFT_OUT else {"protocol": protocol, **document}


def market_json(*keys, statuses=None, protocol=1):
    statuses = statuses or ["active"] * len(keys)
    return _bytes(
        _with_protocol(
            protocol,
            {
                "name": "Acme market",
                "signing_keys": [
                    {"key_id": key.public_key.display_id, "public_key": key.public_key.to_text(), "status": status}
                    for key, status in zip(keys, statuses, strict=True)
                ],
            },
        )
    )


def index_json(sequence=2, protocol=1):
    return _bytes(
        _with_protocol(
            protocol,
            {
                "market": "Acme market",
                "generated_at": "2026-11-17T10:00:00Z",
                "expires_at": "2026-12-17T10:00:00Z",
                "sequence": sequence,
                "revocations_sequence": 1,
                "plugins": [
                    {
                        "id": "weather",
                        "name": "Weather",
                        "summary": "Forecasts.",
                        "publisher": {"name": "Acme"},
                        "versions": [
                            {
                                "version": "0.1.0",
                                "released_at": "2026-11-17T10:00:00Z",
                                "package": {"path": "packages/weather/0.1.0.esplugin", "sha256": "a" * 64, "size": 10},
                                "platform": PLATFORM,
                                "user_permissions": USER_PERMISSIONS,
                            }
                        ],
                    }
                ],
            },
        )
    )


def revocations_json(sequence=1, protocol=1):
    return _bytes(
        _with_protocol(
            protocol,
            {"market": "Acme market", "generated_at": "2026-11-17T10:00:00Z", "sequence": sequence, "revocations": []},
        )
    )


def _file(kind, key):
    return {"market": lambda: market_json(key), "index": index_json, "revocations": revocations_json}[kind]()


def _flip_one_byte(raw):
    # A digit inside the timestamp or the name: the file stays valid JSON of the same shape.
    position = raw.index(b"Acme") if b"Acme" in raw else raw.index(b"2026")
    return raw[:position] + bytes([raw[position] ^ 0x01]) + raw[position + 1 :]


def _signature_with_comment(raw, key, comment):
    return sign(raw, key, trusted_comment=comment, untrusted_comment="hand-made")


KINDS = ["market", "index", "revocations"]
MODELS = {"market": MarketDocument, "index": MarketIndex, "revocations": RevocationList}


@pytest.mark.parametrize("kind", KINDS)
def test_a_signed_file_reads_back_with_its_key(kind, market_key):
    raw = _file(kind, market_key)

    verified = read_market_file(kind, raw, sign_market_file(kind, raw, market_key), [market_key.public_key])

    assert isinstance(verified.document, MODELS[kind])
    assert verified.signed_by == market_key.public_key
    assert verified.sha256 == hashlib.sha256(raw).hexdigest()
    assert verified.skipped_entries == ()


@pytest.mark.parametrize(
    ("kind", "comment"),
    [
        ("market", "market protocol=1"),
        ("index", "index sequence=2 sha256={sha256}"),
        ("revocations", "revocations sequence=1 sha256={sha256}"),
    ],
)
def test_the_trusted_comment_names_the_kind_sequence_and_sha256(kind, comment, market_key):
    raw = _file(kind, market_key)

    signature = sign_market_file(kind, raw, market_key)

    assert signature.splitlines()[2] == "trusted comment: " + comment.format(sha256=hashlib.sha256(raw).hexdigest())


def test_a_signature_accepts_bytes_as_well_as_text(market_key):
    raw = index_json()
    signature = sign_market_file("index", raw, market_key).encode("utf-8")

    assert read_market_file("index", raw, signature, [market_key.public_key]).document.sequence == 2


@pytest.mark.parametrize("kind", KINDS)
def test_one_changed_byte_is_signature_invalid(kind, market_key):
    raw = _file(kind, market_key)
    signature = sign_market_file(kind, raw, market_key)

    with pytest.raises(MarketFileError) as refused:
        read_market_file(kind, _flip_one_byte(raw), signature, [market_key.public_key])

    assert refused.value.code == "signature_invalid"


def test_a_key_that_is_not_trusted_is_refused_and_named(market_key):
    raw = index_json()
    signature = sign_market_file("index", raw, market_key)

    with pytest.raises(MarketFileError) as refused:
        read_market_file("index", raw, signature, [generate_secret_key().public_key])

    assert refused.value.code == "unknown_key"
    assert refused.value.key_id == market_key.public_key.display_id


def test_another_key_with_the_trusted_key_s_id_is_refused(market_key):
    impostor = SecretKey(key_id=market_key.key_id, seed=generate_secret_key().seed)
    raw = index_json()

    with pytest.raises(MarketFileError) as refused:
        read_market_file("index", raw, sign_market_file("index", raw, impostor), [market_key.public_key])

    assert refused.value.code == "signature_invalid"


def test_a_file_verifies_when_two_trusted_keys_share_its_key_id(market_key):
    other_with_same_id = SecretKey(key_id=market_key.key_id, seed=generate_secret_key().seed)
    raw = index_json()
    signature = sign_market_file("index", raw, market_key)

    verified = read_market_file("index", raw, signature, [other_with_same_id.public_key, market_key.public_key])

    assert verified.signed_by == market_key.public_key


@pytest.mark.parametrize(
    ("kind", "comment"),
    [
        ("index", "index sequence=3 sha256={sha256}"),
        ("revocations", "revocations sequence=2 sha256={sha256}"),
        ("index", "index sequence=2 sha256=" + "0" * 64),
        ("revocations", "revocations sequence=1 sha256=" + "0" * 64),
        ("index", "revocations sequence=2 sha256={sha256}"),
        ("index", "market protocol=1"),
        ("index", "market protocol=2"),
        ("market", "index sequence=1 sha256={sha256}"),
        ("index", "index sequence=02 sha256={sha256}"),
        ("market", "market protocol=01"),
        ("market", "market protocol=two"),
        ("market", "market protocol=-2"),
    ],
    ids=[
        "index sequence differs",
        "revocations sequence differs",
        "index sha256 differs",
        "revocations sha256 differs",
        "index signed as revocations",
        "index signed as market",
        "index signed as a market of another protocol",
        "market signed as index",
        "sequence with a leading zero",
        "market protocol with a leading zero",
        "market protocol not a number",
        "market protocol negative",
    ],
)
def test_a_trusted_comment_that_does_not_name_the_file_is_refused(kind, comment, market_key):
    raw = _file(kind, market_key)
    signature = _signature_with_comment(raw, market_key, comment.format(sha256=hashlib.sha256(raw).hexdigest()))

    with pytest.raises(MarketFileError) as refused:
        read_market_file(kind, raw, signature, [market_key.public_key])

    assert refused.value.code == "signature_invalid"


def test_the_signature_of_an_older_index_does_not_cover_a_newer_one(market_key):
    older_signature = sign_market_file("index", index_json(sequence=2), market_key)

    with pytest.raises(MarketFileError) as refused:
        read_market_file("index", index_json(sequence=3), older_signature, [market_key.public_key])

    assert refused.value.code == "signature_invalid"


def _file_of_protocol(kind, key, protocol):
    return {
        "market": lambda: market_json(key, protocol=protocol),
        "index": lambda: index_json(protocol=protocol),
        "revocations": lambda: revocations_json(protocol=protocol),
    }[kind]()


def _comment_for(kind, raw):
    return {
        "market": lambda: market_trusted_comment(),
        "index": lambda: index_trusted_comment(2, raw),
        "revocations": lambda: revocations_trusted_comment(1, raw),
    }[kind]()


@pytest.mark.parametrize(
    ("kind", "protocol", "message", "problem"),
    [
        (
            "index",
            2,
            "index.json uses market protocol 2; this reader supports protocol 1 only.",
            "is 2; this reader supports protocol 1 only",
        ),
        (
            "revocations",
            2,
            "revocations.json uses market protocol 2; this reader supports protocol 1 only.",
            "is 2; this reader supports protocol 1 only",
        ),
        (
            "market",
            2,
            "market.json uses market protocol 2; this reader supports protocol 1 only.",
            "is 2; this reader supports protocol 1 only",
        ),
        (
            "index",
            0,
            "index.json uses market protocol 0; this reader supports protocol 1 only.",
            "is 0; this reader supports protocol 1 only",
        ),
        (
            "index",
            -1,
            "index.json uses market protocol -1; this reader supports protocol 1 only.",
            "is -1; this reader supports protocol 1 only",
        ),
        (
            "index",
            10**19 - 1,
            "index.json uses market protocol 9999999999999999999; this reader supports protocol 1 only.",
            "is 9999999999999999999; this reader supports protocol 1 only",
        ),
        (
            "index",
            10**19,
            "index.json uses a market protocol number too large to show; this reader supports protocol 1 only.",
            "is a number too large to show; this reader supports protocol 1 only",
        ),
        (
            "index",
            -(10**19),
            "index.json uses a market protocol number too large to show; this reader supports protocol 1 only.",
            "is a number too large to show; this reader supports protocol 1 only",
        ),
        (
            "index",
            10**4000,
            "index.json uses a market protocol number too large to show; this reader supports protocol 1 only.",
            "is a number too large to show; this reader supports protocol 1 only",
        ),
    ],
    ids=[
        "index 2",
        "revocations 2",
        "market 2",
        "index 0",
        "index negative",
        "index of 19 digits",
        "index of 20 digits",
        "index of 20 digits negative",
        "index of 4001 digits",
    ],
)
def test_a_validly_signed_file_of_another_protocol_is_refused_as_unsupported(kind, protocol, message, problem, market_key):
    raw = _file_of_protocol(kind, market_key, protocol)
    signature = _signature_with_comment(raw, market_key, _comment_for(kind, raw))

    with pytest.raises(MarketFileError) as refused:
        read_market_file(kind, raw, signature, [market_key.public_key])

    assert refused.value.code == "unsupported_protocol"
    assert refused.value.message == message
    assert refused.value.problems == (Problem(f"{kind}.protocol", problem),)


@pytest.mark.parametrize(
    ("comment", "message"),
    [
        ("market protocol=2", "market.json uses market protocol 2; this reader supports protocol 1 only."),
        ("market protocol=0", "market.json uses market protocol 0; this reader supports protocol 1 only."),
        (
            "market protocol=" + "9" * 19,
            "market.json uses market protocol 9999999999999999999; this reader supports protocol 1 only.",
        ),
        (
            "market protocol=1" + "0" * 19,
            "market.json uses a market protocol number too large to show; this reader supports protocol 1 only.",
        ),
    ],
    ids=["2", "0", "19 digits", "20 digits"],
)
def test_a_market_signed_for_another_protocol_is_refused_as_unsupported(comment, message, market_key):
    raw = market_json(market_key)

    with pytest.raises(MarketFileError) as refused:
        read_market_file("market", raw, _signature_with_comment(raw, market_key, comment), [market_key.public_key])

    assert refused.value.code == "unsupported_protocol"
    assert refused.value.message == message
    assert refused.value.key_id == market_key.public_key.display_id


@pytest.mark.parametrize("kind", KINDS)
def test_a_file_of_another_protocol_whose_signature_does_not_verify_is_signature_invalid(kind, market_key):
    raw = _file_of_protocol(kind, market_key, 2)
    signature = _signature_with_comment(raw, market_key, _comment_for(kind, raw))

    with pytest.raises(MarketFileError) as refused:
        read_market_file(kind, _flip_one_byte(raw), signature, [market_key.public_key])

    assert refused.value.code == "signature_invalid"


def test_a_market_signed_for_another_protocol_whose_signature_does_not_verify_is_signature_invalid(market_key):
    raw = market_json(market_key)
    signature = _signature_with_comment(raw, market_key, "market protocol=2")

    with pytest.raises(MarketFileError) as refused:
        read_market_file("market", _flip_one_byte(raw), signature, [market_key.public_key])

    assert refused.value.code == "signature_invalid"


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize(
    ("protocol", "problem"),
    [
        ("1", "Input should be 1"),
        (True, "Input should be 1"),
        (False, "Input should be 1"),
        (2.0, "Input should be 1"),
        (None, "Input should be 1"),
        (_LEFT_OUT, "Field required"),
    ],
    ids=["text", "true", "false", "float", "null", "missing"],
)
def test_a_protocol_that_is_not_an_integer_is_invalid(kind, protocol, problem, market_key):
    raw = _file_of_protocol(kind, market_key, protocol)
    signature = _signature_with_comment(raw, market_key, _comment_for(kind, raw))

    with pytest.raises(MarketFileError) as refused:
        read_market_file(kind, raw, signature, [market_key.public_key])

    assert refused.value.code == "invalid"
    assert refused.value.problems == (Problem(f"{kind}.protocol", problem),)


def test_a_protocol_of_more_digits_than_json_is_read_is_invalid(market_key):
    raw = index_json().replace(b'"protocol": 1', b'"protocol": 1' + b"0" * 5000)
    signature = _signature_with_comment(raw, market_key, index_trusted_comment(2, raw))

    with pytest.raises(MarketFileError) as refused:
        read_market_file("index", raw, signature, [market_key.public_key])

    assert refused.value.code == "invalid"
    assert refused.value.problems == (
        Problem("index", "index.json has a number with more digits than a JSON reader accepts"),
    )


def test_a_self_signed_market_of_another_protocol_is_refused_as_unsupported(market_key):
    raw = market_json(market_key, protocol=2)

    with pytest.raises(MarketFileError) as refused:
        read_market_self_signed(raw, _signature_with_comment(raw, market_key, market_trusted_comment()))

    assert refused.value.code == "unsupported_protocol"
    assert refused.value.message == "market.json uses market protocol 2; this reader supports protocol 1 only."


def test_a_self_signed_market_signed_for_another_protocol_is_refused_as_unsupported(market_key):
    raw = market_json(market_key)

    with pytest.raises(MarketFileError) as refused:
        read_market_self_signed(raw, _signature_with_comment(raw, market_key, "market protocol=2"))

    assert refused.value.code == "unsupported_protocol"


def test_a_file_that_is_not_json_is_invalid(market_key):
    raw = b"{not json"
    signature = _signature_with_comment(raw, market_key, f"index sequence=1 sha256={hashlib.sha256(raw).hexdigest()}")

    with pytest.raises(MarketFileError) as refused:
        read_market_file("index", raw, signature, [market_key.public_key])

    assert refused.value.code == "invalid"


@pytest.mark.parametrize(
    ("protocol", "code"), [(2, "unsupported_protocol"), ("1", "invalid")], ids=["another protocol", "not an integer"]
)
def test_signing_refuses_a_file_that_breaks_the_protocol(protocol, code, market_key):
    with pytest.raises(MarketFileError) as refused:
        sign_market_file("index", index_json(protocol=protocol), market_key)

    assert refused.value.code == code


def test_a_file_over_its_cap_is_refused_before_its_signature_is_read(market_key):
    with pytest.raises(MarketFileError) as refused:
        read_market_file("index", b" " * (MAX_INDEX_FILE_BYTES + 1), "not a signature", [market_key.public_key])

    assert refused.value.code == "invalid"


@pytest.mark.parametrize(
    "signature",
    ["not a signature", b"\xff\xfe"],
    ids=["malformed", "not UTF-8"],
)
def test_a_malformed_signature_file_is_signature_invalid(signature, market_key):
    with pytest.raises(MarketFileError) as refused:
        read_market_file("index", index_json(), signature, [market_key.public_key])

    assert refused.value.code == "signature_invalid"


@pytest.mark.parametrize(
    "signature",
    ["x" * 4097, b"x" * 4097, "\N{EURO SIGN}" * 1366],
    ids=["text", "bytes", "1366 characters, 4098 bytes in UTF-8"],
)
def test_a_signature_file_over_4096_bytes_is_refused_unread(signature, market_key):
    with pytest.raises(MarketFileError) as refused:
        read_market_file("index", index_json(), signature, [market_key.public_key])

    assert refused.value.code == "signature_invalid"
    assert refused.value.message == "index.json.minisig is larger than 4096 bytes"


def test_a_self_signed_market_names_the_key_it_lists(market_key):
    raw = market_json(market_key)

    verified = read_market_self_signed(raw, sign_market_file("market", raw, market_key))

    assert verified.signed_by == market_key.public_key
    assert verified.document.name == "Acme market"


def test_a_self_signed_market_must_be_signed_by_a_key_it_lists(market_key):
    raw = market_json(market_key)
    stranger = generate_secret_key()

    with pytest.raises(MarketFileError) as refused:
        read_market_self_signed(raw, sign_market_file("market", raw, stranger))

    assert refused.value.code == "unknown_key"
    assert refused.value.key_id == stranger.public_key.display_id
    assert refused.value.message == (
        f"market.json is signed with key {stranger.public_key.display_id}, which it does not list"
    )


def test_a_self_signed_market_rotating_its_key_is_read_with_the_retiring_signer(market_key):
    new_key = generate_secret_key()
    raw = market_json(market_key, new_key, statuses=["retiring", "active"])

    verified = read_market_self_signed(raw, sign_market_file("market", raw, market_key))

    assert verified.signed_by == market_key.public_key
    assert verified.document.rotating


def test_a_self_signed_market_signed_by_a_key_sharing_a_listed_key_s_id_is_refused(market_key):
    same_id = SecretKey(key_id=market_key.key_id, seed=generate_secret_key().seed)
    raw = market_json(market_key)

    with pytest.raises(MarketFileError) as refused:
        read_market_self_signed(raw, sign_market_file("market", raw, same_id))

    assert refused.value.code == "signature_invalid"


@pytest.mark.parametrize(
    "statuses", [["active", "retiring"], ["retiring", "active"]], ids=["signer active", "signer retiring"]
)
def test_market_json_verifies_with_a_trusted_key_it_lists_in_any_status(statuses, market_key):
    other = generate_secret_key()
    raw = market_json(market_key, other, statuses=statuses)

    verified = read_market_file("market", raw, sign_market_file("market", raw, market_key), [market_key.public_key])

    assert verified.signed_by == market_key.public_key


def test_market_json_signed_with_a_trusted_key_it_does_not_list_is_refused(market_key):
    """A key trusted for this market that the file it signs leaves out: whoever holds it could
    otherwise hand the market over to keys that never endorsed themselves."""
    listed = generate_secret_key()
    raw = market_json(listed)

    with pytest.raises(MarketFileError) as refused:
        read_market_file(
            "market", raw, sign_market_file("market", raw, market_key), [market_key.public_key, listed.public_key]
        )

    assert refused.value.code == "signature_invalid"
    assert refused.value.key_id == market_key.public_key.display_id
    assert refused.value.message == (
        f"market.json is signed with key {market_key.public_key.display_id}, "
        "which it does not list as a signing key"
    )


def test_market_json_listing_another_key_with_the_signer_s_id_is_refused(market_key):
    same_id = SecretKey(key_id=market_key.key_id, seed=generate_secret_key().seed)
    raw = market_json(same_id)

    with pytest.raises(MarketFileError) as refused:
        read_market_file("market", raw, sign_market_file("market", raw, market_key), [market_key.public_key])

    assert refused.value.code == "signature_invalid"


def test_index_json_is_not_bound_by_the_signer_rule(market_key):
    """Only market.json lists keys; the index is checked against the keys the caller trusts."""
    raw = index_json()

    verified = read_market_file("index", raw, sign_market_file("index", raw, market_key), [market_key.public_key])

    assert verified.signed_by == market_key.public_key


def test_a_self_signed_market_with_a_changed_byte_is_refused(market_key):
    raw = market_json(market_key)
    signature = sign_market_file("market", raw, market_key)

    with pytest.raises(MarketFileError) as refused:
        read_market_self_signed(_flip_one_byte(raw), signature)

    assert refused.value.code == "signature_invalid"


def test_the_fingerprint_of_a_minisign_key_is_stable():
    # Computed independently: tail -1 minisign.pub | base64 -d | openssl dgst -sha256 -binary | base64
    public_key = PublicKey.from_text((MINISIGN_FIXTURES / "minisign.pub").read_text())

    assert public_key.fingerprint == "SHA256:EROvtj/A2/79/gOJv1xLB1aucJrabY4Q5KpHkMqyLJs"


def test_two_keys_with_the_same_key_id_have_different_fingerprints(market_key):
    same_id = SecretKey(key_id=market_key.key_id, seed=generate_secret_key().seed).public_key

    assert same_id.display_id == market_key.public_key.display_id
    assert same_id.fingerprint != market_key.public_key.fingerprint


def test_a_fingerprint_is_unpadded_base64_of_a_sha256(market_key):
    assert re.fullmatch(r"SHA256:[A-Za-z0-9+/]{43}", market_key.public_key.fingerprint)


# An index made for a newer EpicStaff: what this one cannot read is left out, entry by entry.
# `sign_market_file` refuses such a file, so these are signed by hand, as a newer SDK would.

NEWER_PLATFORM = {**PLATFORM, "hook_api": 2}
ACCESS = {"resource_type": "flows", "actions": ["read"], "reason": "Reads your flows."}


def _version(version="0.1.0", **changes):
    return {
        "version": version,
        "released_at": "2026-11-17T10:00:00Z",
        "package": {"path": f"packages/any/{version}.esplugin", "sha256": "a" * 64, "size": 10},
        "platform": PLATFORM,
        "user_permissions": USER_PERMISSIONS,
        **changes,
    }


def _plugin(plugin_id, *versions, **changes):
    return {
        "id": plugin_id,
        "name": plugin_id.title(),
        "summary": "A plugin.",
        "publisher": {"name": "Acme"},
        "versions": list(versions) or [_version()],
        **changes,
    }


def _listing(*plugins, **changes):
    return _bytes(
        {
            "protocol": 1,
            "market": "Acme market",
            "generated_at": "2026-11-17T10:00:00Z",
            "expires_at": "2026-12-17T10:00:00Z",
            "sequence": 2,
            "revocations_sequence": 1,
            "plugins": list(plugins),
            **changes,
        }
    )


def _read_index_signed_by_hand(raw, key):
    sequence = json.loads(raw)["sequence"]
    signature = _signature_with_comment(raw, key, index_trusted_comment(sequence, raw))
    return read_market_file("index", raw, signature, [key.public_key])


def _locations(problems):
    return [problem.loc for problem in problems]


@pytest.mark.parametrize(
    ("entry", "plugin_id", "locations"),
    [
        (
            _plugin("newer", _version(platform=NEWER_PLATFORM)),
            "newer",
            ["index.plugins[1].versions[0].platform.hook_api"],
        ),
        (
            _plugin("newer", _version(access=[{**ACCESS, "scope": "organization"}])),
            "newer",
            ["index.plugins[1].versions[0].access[0].scope"],
        ),
        (_plugin("newer", summary=""), "newer", ["index.plugins[1].summary"]),
        ("not a plugin", None, ["index.plugins[1]"]),
        ({**_plugin("seven"), "id": 7}, None, ["index.plugins[1].id"]),
        ({**_plugin("seven"), "id": "\u0000x"}, None, ["index.plugins[1].id"]),
        ({**_plugin("seven"), "id": "\ud800x"}, None, ["index.plugins[1].id"]),
        ({**_plugin("seven"), "id": "a" * 300}, None, ["index.plugins[1].id"]),
        (_plugin("newer", versions=[]), "newer", ["index.plugins[1].versions"]),
        (_plugin("newer", versions={"0.1.0": _version()}), "newer", ["index.plugins[1].versions"]),
    ],
    ids=[
        "a newer hook api",
        "a field an access item does not have",
        "a plugin field",
        "not an object",
        "no string id",
        "an id with a NUL",
        "an id with a lone surrogate",
        "an id too long to report",
        "no versions",
        "versions not a list",
    ],
)
def test_a_plugin_this_epicstaff_cannot_read_is_skipped_and_the_others_kept(entry, plugin_id, locations, market_key):
    raw = _listing(_plugin("weather"), entry, _plugin("radar"))

    verified = _read_index_signed_by_hand(raw, market_key)

    assert [plugin.id for plugin in verified.document.plugins] == ["weather", "radar"]
    [skipped] = verified.skipped_entries
    assert (skipped.plugin_id, skipped.version, skipped.whole_plugin) == (plugin_id, None, True)
    assert _locations(skipped.problems) == locations


@pytest.mark.parametrize(
    ("unreadable", "version"),
    [
        (_version("0.2.0", platform=NEWER_PLATFORM), "0.2.0"),
        ("0.2.0", None),
        ({**_version("0.2.0"), "version": 2}, None),
    ],
    ids=["a newer hook api", "not an object", "no string version"],
)
def test_one_unreadable_version_is_skipped_and_its_plugin_kept_with_the_others(unreadable, version, market_key):
    raw = _listing(_plugin("weather", _version("0.3.0"), unreadable, _version("0.1.0")))

    verified = _read_index_signed_by_hand(raw, market_key)

    [weather] = verified.document.plugins
    assert [entry.version for entry in weather.versions] == ["0.3.0", "0.1.0"]
    [skipped] = verified.skipped_entries
    assert (skipped.plugin_id, skipped.version, skipped.whole_plugin) == ("weather", version, False)
    assert _locations(skipped.problems)[0].startswith("index.plugins[0].versions[1]")


SOURCE = {"repository": "https://git.example.com/acme/weather", "commit": "a" * 40}


def test_a_version_with_a_source_visibility_this_epicstaff_does_not_know_is_skipped(market_key):
    raw = _listing(
        _plugin(
            "weather",
            _version("0.3.0", source={**SOURCE, "visibility": "private"}),
            _version("0.2.0", source={**SOURCE, "visibility": "internal"}),
            _version("0.1.0", source=SOURCE),
        )
    )

    verified = _read_index_signed_by_hand(raw, market_key)

    [weather] = verified.document.plugins
    assert [(entry.version, entry.source.visibility) for entry in weather.versions] == [
        ("0.3.0", "private"),
        ("0.1.0", None),
    ]
    [skipped] = verified.skipped_entries
    assert (skipped.plugin_id, skipped.version, skipped.whole_plugin) == ("weather", "0.2.0", False)
    assert _locations(skipped.problems) == ["index.plugins[0].versions[1].source.visibility"]


ICON = {"path": "packages/weather/media/icon.svg", "sha256": "b" * 64, "size": 100}


def _screenshot(name, **changes):
    return {"path": f"packages/weather/media/{name}", "sha256": "c" * 64, "size": 100, **changes}


@pytest.mark.parametrize(
    "icon",
    [
        {**ICON, "path": "packages/weather/media/icon.avif"},
        {**ICON, "size": 64 * 1024 + 1},
        "packages/weather/media/icon.svg",
        {**ICON, "sha256": "not a hash"},
    ],
    ids=["a format this epicstaff does not know", "over the cap", "a bare path", "a broken reference"],
)
def test_an_icon_this_epicstaff_cannot_use_is_dropped_and_the_plugin_kept(icon, market_key):
    raw = _listing(_plugin("weather", icon=icon), _plugin("radar"))

    verified = _read_index_signed_by_hand(raw, market_key)

    [weather, radar] = verified.document.plugins
    assert (weather.id, weather.icon, radar.id) == ("weather", None, "radar")
    assert (verified.skipped_entry_count, verified.dropped_image_count) == (0, 1)


def test_only_the_screenshots_this_epicstaff_cannot_use_are_dropped_in_order(market_key):
    screenshots = [
        _screenshot("one.png", caption="First"),
        _screenshot("two.avif"),
        _screenshot("three.webp"),
        _screenshot("four.png", size=1024 * 1024 + 1),
        _screenshot("five.png", caption="x" * 161),
    ]
    raw = _listing(_plugin("weather", icon=ICON, screenshots=screenshots))

    verified = _read_index_signed_by_hand(raw, market_key)

    [weather] = verified.document.plugins
    assert [(screenshot.path.rsplit("/", 1)[1], screenshot.caption) for screenshot in weather.screenshots] == [
        ("one.png", "First"),
        ("three.webp", None),
    ]
    assert weather.icon is not None
    assert (verified.skipped_entry_count, verified.dropped_image_count) == (0, 3)


@pytest.mark.parametrize(
    ("screenshots", "kept", "dropped"),
    [
        ([_screenshot(f"{position}.png") for position in range(12)], 10, 2),
        ({"first": _screenshot("one.png")}, 0, 1),
        ([], 0, 0),
    ],
    ids=["more than ten", "not a list", "none"],
)
def test_screenshots_past_ten_or_not_in_a_list_are_dropped(screenshots, kept, dropped, market_key):
    verified = _read_index_signed_by_hand(_listing(_plugin("weather", screenshots=screenshots)), market_key)

    [weather] = verified.document.plugins
    assert (len(weather.screenshots), verified.dropped_image_count) == (kept, dropped)


def test_the_images_of_a_plugin_skipped_for_another_reason_are_not_counted(market_key):
    broken = _plugin("newer", _version(platform=NEWER_PLATFORM), icon="packages/newer/icon.svg")

    verified = _read_index_signed_by_hand(_listing(_plugin("weather"), broken), market_key)

    [skipped] = verified.skipped_entries
    assert skipped.plugin_id == "newer"
    assert _locations(skipped.problems) == ["index.plugins[1].versions[0].platform.hook_api"]
    assert verified.dropped_image_count == 0


def test_a_market_cannot_sign_an_index_with_an_image_epicstaff_would_drop(market_key):
    raw = _listing(_plugin("weather", screenshots=[_screenshot("shot.gif")]))

    with pytest.raises(MarketFileError) as refused:
        sign_market_file("index", raw, market_key)

    assert _locations(refused.value.problems) == ["index.plugins[0].screenshots[0]"]


def test_a_plugin_none_of_whose_versions_can_be_read_is_skipped_whole_with_every_version_s_problem(market_key):
    newer = _plugin("newer", _version("0.2.0", platform=NEWER_PLATFORM), _version("0.1.0", platform=NEWER_PLATFORM))

    verified = _read_index_signed_by_hand(_listing(_plugin("weather"), newer), market_key)

    assert [plugin.id for plugin in verified.document.plugins] == ["weather"]
    [skipped] = verified.skipped_entries
    assert (skipped.plugin_id, skipped.version, skipped.whole_plugin) == ("newer", None, True)
    assert _locations(skipped.problems) == [
        "index.plugins[1].versions[0].platform.hook_api",
        "index.plugins[1].versions[1].platform.hook_api",
    ]


def test_a_plugin_whose_own_fields_break_a_rule_is_skipped_whole_with_its_version_problems_too(market_key):
    broken = _plugin("newer", _version("0.2.0", platform=NEWER_PLATFORM), _version("0.1.0"), summary="")

    verified = _read_index_signed_by_hand(_listing(_plugin("weather"), broken), market_key)

    [skipped] = verified.skipped_entries
    assert (skipped.plugin_id, skipped.version, skipped.whole_plugin) == ("newer", None, True)
    assert _locations(skipped.problems) == [
        "index.plugins[1].summary",
        "index.plugins[1].versions[0].platform.hook_api",
    ]


@pytest.mark.parametrize(
    ("plugins", "location"),
    [
        ([_plugin("weather", _version(platform=NEWER_PLATFORM)), _plugin("weather")], "index.plugins"),
        ([_plugin("weather"), {"id": "weather"}], "index.plugins"),
        (
            [_plugin("weather", _version("0.1.0", platform=NEWER_PLATFORM), _version("0.1.0+build.2"))],
            "index.plugins[0].versions",
        ),
        ([_plugin("weather", _version("0.1.0"), {"version": "0.1.0"})], "index.plugins[0].versions"),
    ],
    ids=[
        "an id in a skipped plugin and a kept one",
        "an id in an entry that is barely a plugin",
        "a version in a skipped version and a kept one",
        "a version in an entry that is barely a version",
    ],
)
def test_an_id_or_version_listed_twice_refuses_the_index_even_when_one_entry_is_unreadable(plugins, location, market_key):
    with pytest.raises(MarketFileError) as refused:
        _read_index_signed_by_hand(_listing(*plugins), market_key)

    assert refused.value.code == "invalid"
    assert _locations(refused.value.problems) == [location]


@pytest.mark.parametrize(
    ("changes", "locations"),
    [
        ({"market": ""}, ["index.market"]),
        ({"generated_at": "2026-11-17"}, ["index.generated_at"]),
        ({"expires_at": "2026-11-16T10:00:00Z"}, ["index"]),
        ({"plugins": {"weather": {}}}, ["index.plugins"]),
        ({"revocations_sequence": 0}, ["index.revocations_sequence"]),
        ({"revocations_sequence": "1"}, ["index.revocations_sequence"]),
    ],
    ids=[
        "market",
        "generated_at",
        "expires_at before generated_at",
        "plugins not a list",
        "revocations_sequence below 1",
        "revocations_sequence a string",
    ],
)
def test_a_top_level_field_that_breaks_a_rule_refuses_the_whole_index(changes, locations, market_key):
    raw = _listing(_plugin("weather"), _plugin("newer", _version(platform=NEWER_PLATFORM)), **changes)

    with pytest.raises(MarketFileError) as refused:
        _read_index_signed_by_hand(raw, market_key)

    assert refused.value.code == "invalid"
    assert _locations(refused.value.problems) == locations


def test_one_revocation_that_breaks_a_rule_refuses_the_whole_list(market_key):
    # Leaving it out would hide that the version was pulled back.
    revocation = {"plugin_id": "weather", "versions": ["0.1.0"], "reason": "Leaks data.", "revoked_at": "2026-11-17T10:00:00Z"}
    raw = _bytes(
        {
            "protocol": 1,
            "market": "Acme market",
            "generated_at": "2026-11-17T10:00:00Z",
            "sequence": 1,
            "revocations": [revocation, {"plugin_id": "radar", "versions": "*", "revoked_at": "2026-11-17T10:00:00Z"}],
        }
    )
    signature = _signature_with_comment(raw, market_key, revocations_trusted_comment(1, raw))

    with pytest.raises(MarketFileError) as refused:
        read_market_file("revocations", raw, signature, [market_key.public_key])

    assert refused.value.code == "invalid"
    assert _locations(refused.value.problems) == ["revocations.revocations[1].reason"]


def test_signing_refuses_an_index_entry_this_sdk_cannot_read(market_key):
    raw = _listing(_plugin("weather"), _plugin("newer", _version(platform=NEWER_PLATFORM)))

    with pytest.raises(MarketFileError) as refused:
        sign_market_file("index", raw, market_key)

    assert refused.value.code == "invalid"
    assert _locations(refused.value.problems) == ["index.plugins[1].versions[0].platform.hook_api"]


def _printable(text):
    return not any(unicodedata.category(character) in ("Cc", "Cs") for character in text)


@pytest.mark.parametrize(
    ("key", "location"),
    [
        ("\u0000", "index.plugins[0].versions[0].platform.\\u0000"),
        ("\u009f", "index.plugins[0].versions[0].platform.\\u009f"),
        # pydantic refuses a lone surrogate itself, at the object that holds it.
        ("\ud800", "index.plugins[0].versions[0].platform"),
    ],
    ids=["NUL", "C1 control", "lone surrogate"],
)
def test_a_field_name_with_a_control_character_or_lone_surrogate_leaves_only_printable_problems(key, location, market_key):
    unreadable = _version("0.2.0", platform={**PLATFORM, key: 1})
    raw = _listing(_plugin("weather", unreadable, _version("0.1.0")))

    verified = _read_index_signed_by_hand(raw, market_key)

    [skipped] = verified.skipped_entries
    assert (skipped.plugin_id, skipped.version, skipped.whole_plugin) == ("weather", "0.2.0", False)
    assert _locations(skipped.problems) == [location]
    assert all(_printable(problem.loc) and _printable(problem.message) for problem in skipped.problems)


@pytest.mark.parametrize("version", ["0.2.0\u0000", "0.2.0\ud800"])
def test_a_version_with_a_control_character_or_lone_surrogate_is_not_reported_as_text(version, market_key):
    raw = _listing(_plugin("weather", _version(version), _version("0.1.0")))

    [skipped] = _read_index_signed_by_hand(raw, market_key).skipped_entries

    assert (skipped.plugin_id, skipped.version, skipped.whole_plugin) == ("weather", None, False)


@pytest.mark.parametrize("key", ["\u0000", "\ud800"])
def test_a_refused_revocation_list_reports_only_printable_text(key, market_key):
    # The repeated key is the file's own text, and reaches the problem's message.
    raw = (
        '{"protocol": 1, "market": "Acme market", "generated_at": "2026-11-17T10:00:00Z", "sequence": 1, '
        f'"revocations": [{{"{json.dumps(key)[1:-1]}": 1, "{json.dumps(key)[1:-1]}": 2}}]}}'
    ).encode("ascii")
    signature = _signature_with_comment(raw, market_key, revocations_trusted_comment(1, raw))

    with pytest.raises(MarketFileError) as refused:
        read_market_file("revocations", raw, signature, [market_key.public_key])

    assert refused.value.code == "invalid"
    assert refused.value.problems
    assert all(_printable(problem.loc) and _printable(problem.message) for problem in refused.value.problems)
    assert _printable(refused.value.message)


def test_a_market_file_error_writes_out_control_characters_and_lone_surrogates():
    # Every refusal, whichever check found it, reaches the caller in this form.
    error = MarketFileError("invalid", "index.json\u0000", [Problem("index.plugins.\ud800", "is\u0000 wrong")])

    assert error.message == "index.json\\u0000"
    assert error.problems == (Problem("index.plugins.\\ud800", "is\\u0000 wrong"),)


# However many rules a signed file breaks, what a reader is told about it stays small.


def _platform_with_unknown_keys(count):
    return {**PLATFORM, **{f"unknown_{position}": 1 for position in range(count)}}


def test_a_skipped_entry_lists_ten_problems_and_counts_the_rest(market_key):
    raw = _listing(_plugin("weather", _version("0.2.0", platform=_platform_with_unknown_keys(15)), _version("0.1.0")))

    [skipped] = _read_index_signed_by_hand(raw, market_key).skipped_entries

    assert len(skipped.problems) == 11
    assert skipped.problems[:2] == (
        Problem("index.plugins[0].versions[0].platform.unknown_0", "Extra inputs are not permitted"),
        Problem("index.plugins[0].versions[0].platform.unknown_1", "Extra inputs are not permitted"),
    )
    assert skipped.problems[-1] == Problem("index.plugins[0].versions[0]", "and 5 more")


def test_an_entry_breaking_too_many_rules_to_list_is_reported_by_their_count(market_key):
    raw = _listing(_plugin("weather", _version("0.2.0", platform=_platform_with_unknown_keys(300_000)), _version("0.1.0")))
    signature = _signature_with_comment(raw, market_key, index_trusted_comment(2, raw))
    tracemalloc.start()

    verified = read_market_file("index", raw, signature, [market_key.public_key])

    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    [skipped] = verified.skipped_entries
    assert skipped.problems == (Problem("index.plugins[0].versions[0]", "breaks 300000 rules, too many to list"),)
    # Listing 300000 problems takes about 170 MB more than decoding the file does.
    assert peak < 100_000_000


def test_a_list_of_a_million_items_stops_at_its_cap(market_key):
    raw = _listing(_plugin("weather", _version("0.2.0", access=[1] * 1_000_000), _version("0.1.0")))

    [skipped] = _read_index_signed_by_hand(raw, market_key).skipped_entries

    assert _locations(skipped.problems) == ["index.plugins[0].versions[0].access"]


def test_only_the_first_50_skipped_entries_are_detailed_and_all_are_counted(market_key):
    raw = _listing(_plugin("weather"), *[1] * 1000)

    verified = _read_index_signed_by_hand(raw, market_key)

    assert [plugin.id for plugin in verified.document.plugins] == ["weather"]
    assert verified.skipped_entry_count == 1000
    assert len(verified.skipped_entries) == 50
    assert _locations(verified.skipped_entries[49].problems) == ["index.plugins[50]"]


def test_skipped_versions_of_a_listed_plugin_share_the_50_details_and_are_all_counted(market_key):
    raw = _listing(_plugin("weather", _version("1.0.0"), *[1] * 999), "not a plugin")

    verified = _read_index_signed_by_hand(raw, market_key)

    assert [entry.version for entry in verified.document.plugins[0].versions] == ["1.0.0"]
    assert verified.skipped_entry_count == 1000
    assert len(verified.skipped_entries) == 50
    assert all(not entry.whole_plugin for entry in verified.skipped_entries)


def test_a_plugin_with_many_unreadable_versions_is_skipped_with_ten_problems_and_a_count(market_key):
    raw = _listing(_plugin("weather"), _plugin("newer", *[1] * 999))

    verified = _read_index_signed_by_hand(raw, market_key)

    [skipped] = verified.skipped_entries
    assert (skipped.plugin_id, skipped.whole_plugin, verified.skipped_entry_count) == ("newer", True, 1)
    assert _locations(skipped.problems) == [f"index.plugins[1].versions[{position}]" for position in range(10)] + ["index.plugins[1]"]
    assert skipped.problems[-1].message == "and 989 more"


TOO_MANY_PROBLEM = Problem("index", "more than 1000 entries cannot be read by this EpicStaff; the index is refused")


@pytest.mark.parametrize(
    "plugins",
    [
        [_plugin("weather"), *[1] * 1001],
        [_plugin("weather", _version("1.0.0"), *[1] * 1001)],
        [_plugin("weather"), _plugin("newer", *[1] * 1001)],
        [_plugin("weather", _version("1.0.0"), *[1] * 500), *[1] * 501],
    ],
    ids=["plugins", "versions of a listed plugin", "versions of a skipped plugin", "versions and plugins"],
)
def test_an_index_with_more_than_1000_unreadable_entries_is_refused(plugins, market_key):
    with pytest.raises(MarketFileError) as refused:
        _read_index_signed_by_hand(_listing(*plugins), market_key)

    assert refused.value.code == "invalid"
    # The first entry left out says why.
    assert refused.value.problems[0] == TOO_MANY_PROBLEM
    assert len(refused.value.problems) == 2


def test_an_index_of_millions_of_unreadable_entries_is_refused_without_reading_them_all(market_key):
    raw = json.dumps(json.loads(_listing()) | {"plugins": [{}] * 5_000_000}, separators=(",", ":")).encode("ascii")
    signature = _signature_with_comment(raw, market_key, index_trusted_comment(2, raw))
    started = time.monotonic()

    with pytest.raises(MarketFileError) as refused:
        read_market_file("index", raw, signature, [market_key.public_key])

    # Reading every entry took about 20 seconds; decoding the file takes about one.
    assert time.monotonic() - started < 10
    assert refused.value.problems[0] == TOO_MANY_PROBLEM


@pytest.mark.parametrize(
    ("plugins", "total"),
    [
        ([_plugin("weather")] * 10_000, 9_999),
        ([_plugin("weather", *[_version("0.1.0")] * 10_000)], 9_999),
    ],
    ids=["a plugin id", "a version"],
)
def test_a_refused_index_lists_50_problems_and_counts_the_rest(plugins, total, market_key):
    with pytest.raises(MarketFileError) as refused:
        _read_index_signed_by_hand(_listing(*plugins), market_key)

    assert len(refused.value.problems) == 51
    assert refused.value.problems[-1] == Problem("index", f"and {total - 50} more")
    assert f"{total} problems found" in refused.value.message


def test_a_file_refused_whole_lists_50_problems_and_counts_the_rest(market_key):
    revocation = {"plugin_id": "weather", "versions": "*", "revoked_at": "2026-11-17T10:00:00Z"}
    raw = _bytes(
        {"protocol": 1, "market": "Acme market", "generated_at": "2026-11-17T10:00:00Z", "sequence": 1, "revocations": [revocation] * 200}
    )
    signature = _signature_with_comment(raw, market_key, revocations_trusted_comment(1, raw))

    with pytest.raises(MarketFileError) as refused:
        read_market_file("revocations", raw, signature, [market_key.public_key])

    assert _locations(refused.value.problems) == [f"revocations.revocations[{position}].reason" for position in range(50)] + ["revocations"]
    assert refused.value.problems[-1].message == "and 150 more"


def test_one_access_item_with_millions_of_actions_stops_at_its_cap(market_key):
    # Compact, as 3 million actions written with an indent would pass the 16 MiB cap.
    document = json.loads(_listing(_plugin("weather", _version("0.2.0"), _version("0.1.0"))))
    document["plugins"][0]["versions"][0]["access"] = [{**ACCESS, "actions": ["zz"] * 3_000_000}]
    raw = json.dumps(document, separators=(",", ":")).encode("utf-8")

    verified = _read_index_signed_by_hand(raw, market_key)

    [skipped] = verified.skipped_entries
    assert (skipped.version, skipped.whole_plugin) == ("0.2.0", False)
    [problem] = skipped.problems
    assert problem.loc == "index.plugins[0].versions[0].access[0].actions"
    assert problem.message.startswith("List should have at most 6 items")


# Past the depth the JSON reader follows, and small enough for the 64 KiB cap of market.json.
DEEPLY_NESTED = "[" * 20_000 + "]" * 20_000


@pytest.mark.parametrize(
    ("kind", "comment"),
    [
        ("market", lambda raw: market_trusted_comment()),
        ("index", lambda raw: index_trusted_comment(2, raw)),
        ("revocations", lambda raw: revocations_trusted_comment(1, raw)),
    ],
)
def test_a_file_nested_deeper_than_json_is_read_is_invalid(kind, comment, market_key):
    raw = ('{"protocol": 1, "deep": ' + DEEPLY_NESTED + "}").encode("ascii")
    signature = _signature_with_comment(raw, market_key, comment(raw))

    with pytest.raises(MarketFileError) as refused:
        read_market_file(kind, raw, signature, [market_key.public_key])

    assert refused.value.code == "invalid"
    assert refused.value.problems == (Problem(kind, f"{kind}.json nests values deeper than a JSON reader follows"),)


def test_a_self_signed_market_nested_deeper_than_json_is_read_is_invalid(market_key):
    raw = ('{"protocol": 1, "deep": ' + DEEPLY_NESTED + "}").encode("ascii")

    with pytest.raises(MarketFileError) as refused:
        read_market_self_signed(raw, _signature_with_comment(raw, market_key, market_trusted_comment()))

    assert refused.value.code == "invalid"


ORIGIN = "https://market.example.com"
DEVELOPER = "0b1c2d3e-4f50-4617-8829-3a4b5c6d7e8f"
NONCE = "5f0c8e2a9b7d4c1e3f6a8b0d2c4e6f81a3b5c7d9e1f20416283a4c5e6f708192"
CHALLENGE_LINE = f"market-key-proof origin={ORIGIN} developer={DEVELOPER} nonce={NONCE}"


@pytest.mark.parametrize(
    ("origin", "developer", "nonce", "expected"),
    [
        (ORIGIN, DEVELOPER, NONCE, CHALLENGE_LINE),
        ("https://market.example.com:8443", "alice", "ab" * 16, f"market-key-proof origin=https://market.example.com:8443 developer=alice nonce={'ab' * 16}"),
        ("http://localhost:8080", "dev_1.x", "0" * 128, f"market-key-proof origin=http://localhost:8080 developer=dev_1.x nonce={'0' * 128}"),
        ("http://127.0.0.1", "d", "ff" * 16, f"market-key-proof origin=http://127.0.0.1 developer=d nonce={'ff' * 16}"),
    ],
)
def test_the_key_proof_comment_names_the_market_the_developer_and_the_nonce(origin, developer, nonce, expected):
    assert market_key_proof_comment(origin, developer, nonce) == expected


@pytest.mark.parametrize(
    ("origin", "developer", "nonce"),
    [
        ("https://Market.example.com", DEVELOPER, NONCE),
        ("https://market.example.com/", DEVELOPER, NONCE),
        ("https://market.example.com/api", DEVELOPER, NONCE),
        ("http://market.example.com", DEVELOPER, NONCE),
        ("market.example.com", DEVELOPER, NONCE),
        (ORIGIN, "alice developer=mallory", NONCE),
        (ORIGIN, "", NONCE),
        (ORIGIN, "a" * 65, NONCE),
        (ORIGIN, "-alice", NONCE),
        (ORIGIN, DEVELOPER, "ab" * 15),
        (ORIGIN, DEVELOPER, "0" * 130),
        (ORIGIN, DEVELOPER, NONCE.upper()),
        (ORIGIN, DEVELOPER, NONCE + "a"),
        (ORIGIN, DEVELOPER, NONCE + " nonce=00"),
    ],
    ids=[
        "upper-case host",
        "trailing slash",
        "path",
        "http to another host",
        "no scheme",
        "developer with a space",
        "empty developer",
        "developer too long",
        "developer starting with a dash",
        "nonce too short",
        "nonce too long",
        "upper-case nonce",
        "odd nonce",
        "nonce with a space",
    ],
)
def test_a_key_proof_comment_part_out_of_its_form_is_refused(origin, developer, nonce):
    with pytest.raises(ValueError):
        market_key_proof_comment(origin, developer, nonce)


@pytest.mark.parametrize("ending", ["", "\n", "\r\n"], ids=["none", "line feed", "carriage return"])
def test_a_challenge_is_read_with_or_without_its_line_break(ending):
    challenge = parse_key_proof_challenge(CHALLENGE_LINE + ending)

    assert challenge == KeyProofChallenge(ORIGIN, DEVELOPER, NONCE)
    assert challenge.message == (CHALLENGE_LINE + "\n").encode()


@pytest.mark.parametrize(
    "text",
    [
        "",
        "\n",
        CHALLENGE_LINE + "\n\n",
        CHALLENGE_LINE + "\nmarket-key-proof origin=https://other.example developer=x nonce=" + "00" * 16,
        " " + CHALLENGE_LINE,
        CHALLENGE_LINE.replace("market-key-proof", "market-key-proof2"),
        CHALLENGE_LINE.replace(" developer=", "  developer="),
        f"market-key-proof developer={DEVELOPER} origin={ORIGIN} nonce={NONCE}",
        CHALLENGE_LINE.replace(ORIGIN, "https://market.example.com/path"),
    ],
    ids=[
        "empty",
        "blank line",
        "two line breaks",
        "two challenges",
        "leading space",
        "other prefix",
        "double space",
        "parts out of order",
        "origin with a path",
    ],
)
def test_text_that_is_not_one_challenge_line_is_refused(text):
    with pytest.raises(ValueError):
        parse_key_proof_challenge(text)


def test_a_key_proof_verifies_over_the_challenge_and_carries_it_as_its_trusted_comment(market_key):
    challenge = parse_key_proof_challenge(CHALLENGE_LINE)

    proof = SignatureFile.from_text(sign_key_proof(challenge, market_key))

    assert proof.trusted_comment == CHALLENGE_LINE
    assert proof.verifies_with(market_key.public_key, (CHALLENGE_LINE + "\n").encode())


@pytest.mark.parametrize(
    "other",
    [
        f"market-key-proof origin=https://other.example.com developer={DEVELOPER} nonce={NONCE}",
        f"market-key-proof origin={ORIGIN} developer=mallory nonce={NONCE}",
        f"market-key-proof origin={ORIGIN} developer={DEVELOPER} nonce={'00' * 32}",
    ],
    ids=["another market", "another developer", "another nonce"],
)
def test_a_key_proof_does_not_verify_for_another_challenge(market_key, other):
    proof = SignatureFile.from_text(sign_key_proof(parse_key_proof_challenge(CHALLENGE_LINE), market_key))

    assert not proof.verifies_with(market_key.public_key, (other + "\n").encode())


def test_a_key_proof_does_not_verify_with_another_key(market_key):
    proof = SignatureFile.from_text(sign_key_proof(parse_key_proof_challenge(CHALLENGE_LINE), market_key))

    assert not proof.verifies_with(generate_secret_key().public_key, (CHALLENGE_LINE + "\n").encode())
