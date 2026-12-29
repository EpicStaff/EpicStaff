import hashlib
import hmac
import json
from pathlib import Path

import pytest

from tables.services.session_callbacks.signing import canonical_body, sign

CONTRACTS_DIR = Path(__file__).resolve().parents[1] / "contracts"
# The final callback and the "session paused" notice; chat keeps byte-identical copies.
CONTRACT_FILES = ["session_callback_contract.json", "session_callback_notice_contract.json"]


def _contract(name: str) -> dict:
    return json.loads((CONTRACTS_DIR / name).read_text(encoding="utf-8"))


@pytest.mark.parametrize("name", CONTRACT_FILES)
def test_canonical_body_is_sorted_and_compact(name):
    contract = _contract(name)
    assert canonical_body(contract["payload"]) == contract["body"]


@pytest.mark.parametrize("name", CONTRACT_FILES)
def test_signature_matches_contract_vector(name):
    contract = _contract(name)
    expected = "sha256=" + hmac.new(
        contract["secret"].encode(),
        f"{contract['timestamp']}.{contract['body']}".encode(),
        hashlib.sha256,
    ).hexdigest()
    assert contract["signature"] == expected, "update the fixture's signature to this value"
    assert sign(contract["secret"], contract["timestamp"], contract["body"]) == expected
