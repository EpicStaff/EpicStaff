"""Regenerate the market protocol fixtures that es-marketplace vendors with the SDK.

    uv run --frozen --project src/plugin_sdk python src/plugin_sdk/tests/fixtures/market/regenerate.py

index-build.json                             valid: a version built by the market (with its
                                             source), two built by the developer (with and
                                             without a declared source), and one not stated
index-build-developer-with-source.json       invalid: built by the developer, with a source
index-build-declared-without-developer.json  invalid: a declared source on a market build
index-build-unknown-builder.json             valid: builders a later protocol may add, read as
                                             if `build` were absent (with and without a source)
key-proof.challenge                          a market's key-proof challenge, as its file
key-proof.challenge.minisig                  the proof: signed with ../minisign/minisign.key
key-proof.pub                                the public key the proof verifies with

The key is the minisign test key made by the reference tool (../minisign/regenerate.sh), and
Ed25519 signatures are deterministic, so a run at the same key writes the same bytes. The tests
in test_market_fixtures.py check every file against the models, the published schema and the
signing code.
"""

import json
from pathlib import Path

from epicstaff_plugin.signing import KeyProofChallenge, SecretKey, sign_key_proof

HERE = Path(__file__).resolve().parent
MINISIGN = HERE.parent / "minisign"

REPOSITORY = "https://git.example.com/acme/weather"
COMMIT = "0123456789abcdef0123456789abcdef01234567"
DECLARED_COMMIT = "89abcdef0123456789abcdef0123456789abcdef"
KEY_PROOF = KeyProofChallenge(
    origin="https://market.example.com",
    developer="0b1c2d3e-4f50-4617-8829-3a4b5c6d7e8f",
    nonce="5f0c8e2a9b7d4c1e3f6a8b0d2c4e6f81a3b5c7d9e1f20416283a4c5e6f708192",
)


def _version(version: str, **fields: object) -> dict[str, object]:
    return {
        "version": version,
        "channel": "stable",
        "released_at": "2026-11-20T10:00:00Z",
        "package": {
            "path": f"packages/weather/{version}.esplugin",
            "sha256": "a" * 64,
            "size": 1024,
        },
        **fields,
        "platform": {"frame_protocol": 1, "gateway_context": 1, "hook_api": 1},
        "access": [],
        "user_permissions": [
            {
                "action": "read",
                "description": "Open Weather.",
                "defaults": {"org_admin": True, "member": True, "viewer": True},
            }
        ],
        "outbound_hosts": [],
    }


def _index(versions: list[dict[str, object]]) -> dict[str, object]:
    return {
        "protocol": 1,
        "market": "Fixture market",
        "generated_at": "2026-11-20T10:00:00Z",
        "expires_at": "2027-11-20T10:00:00Z",
        "sequence": 4,
        "revocations_sequence": 1,
        "plugins": [
            {
                "id": "weather",
                "name": "Weather",
                "summary": "Forecasts for your workspace.",
                "publisher": {"name": "Acme"},
                "repository": REPOSITORY,
                "versions": versions,
            }
        ],
    }


VALID_VERSIONS = [
    _version("1.3.0"),
    _version("1.2.0", build={"by": "developer"}),
    _version(
        "1.1.0",
        build={
            "by": "developer",
            "declared_source": {"repository": REPOSITORY, "commit": DECLARED_COMMIT},
        },
    ),
    _version(
        "1.0.0",
        source={"repository": REPOSITORY, "commit": COMMIT, "tag": "v1.0.0", "visibility": "public"},
        build={"by": "market"},
    ),
]


def _write_json(name: str, document: object) -> None:
    (HERE / name).write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8")


def main() -> None:
    _write_json("index-build.json", _index(VALID_VERSIONS))
    _write_json(
        "index-build-developer-with-source.json",
        _index(
            [
                _version(
                    "1.0.0",
                    source={"repository": REPOSITORY, "commit": COMMIT},
                    build={"by": "developer"},
                )
            ]
        ),
    )
    _write_json(
        "index-build-declared-without-developer.json",
        _index(
            [
                _version(
                    "1.0.0",
                    source={"repository": REPOSITORY, "commit": COMMIT},
                    build={
                        "by": "market",
                        "declared_source": {"repository": REPOSITORY, "commit": COMMIT},
                    },
                )
            ]
        ),
    )
    _write_json(
        "index-build-unknown-builder.json",
        _index(
            [
                _version("1.1.0", build={"by": "ci", "declared_source": {"pipeline": "nightly"}}),
                _version(
                    "1.0.0",
                    source={"repository": REPOSITORY, "commit": COMMIT},
                    build={"by": "reproducible"},
                ),
            ]
        ),
    )
    secret_key = SecretKey.from_file_text((MINISIGN / "minisign.key").read_text(encoding="ascii"))
    (HERE / "key-proof.challenge").write_bytes(KEY_PROOF.message)
    (HERE / "key-proof.challenge.minisig").write_text(
        sign_key_proof(KEY_PROOF, secret_key), encoding="ascii"
    )
    (HERE / "key-proof.pub").write_text(secret_key.public_key.to_file_text(), encoding="ascii")


if __name__ == "__main__":
    main()
