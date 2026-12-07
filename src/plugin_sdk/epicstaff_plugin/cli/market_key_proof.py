"""`epicstaff-plugin market dev keys proof`: sign a market's key-proof challenge offline, so the
market can register your public key as one that signs your uploads. (`market dev keys register`
does the challenge, the proof and the registration in one step.)

The proof is printed on standard output, to paste into the market's console with the public
key. What it binds (the market, your developer id and the key) goes to standard error, so read
it before you paste: a challenge naming another developer id would register your key to that
account. With `--json`, all of it is the one JSON document on standard output.
"""

import sys
from pathlib import Path
from typing import Any

from epicstaff_plugin.cli.keys import read_secret_key
from epicstaff_plugin.cli.output import Output, UsageError
from epicstaff_plugin.signing import parse_key_proof_challenge, sign_key_proof

# A challenge is one line of about 200 characters; this bounds what is read for it.
MAX_CHALLENGE_BYTES = 4096
STANDARD_INPUT = "-"


def market_key_proof(
    key_path: Path, challenge_file: Path | None, challenge: str | None, output: Output
) -> dict[str, Any]:
    challenge_text = _challenge_text(challenge_file, challenge)
    try:
        parsed = parse_key_proof_challenge(challenge_text)
    except ValueError as error:
        raise UsageError(f"the challenge: {error}") from None
    secret_key = read_secret_key(key_path)
    public_key = secret_key.public_key
    proof = sign_key_proof(parsed, secret_key)
    data = {
        "proof": proof,
        "origin": parsed.origin,
        "developer": parsed.developer,
        "key_id": public_key.display_id,
        "fingerprint": public_key.fingerprint,
        "public_key": public_key.to_text(),
    }
    if output.json_mode:
        return data
    sys.stdout.write(proof)
    output.note(
        f"signed the key proof for developer {parsed.developer} at {parsed.origin} with key "
        f"{public_key.display_id} ({public_key.fingerprint})"
    )
    output.note(f"public key: {public_key.to_text()}")
    output.note(
        "Paste the public key and the proof above into the market's console. Check that the "
        "market and developer id are yours first."
    )
    return data


def _challenge_text(challenge_file: Path | None, challenge: str | None) -> str:
    if challenge is not None and challenge != STANDARD_INPUT:
        return challenge
    try:
        if challenge == STANDARD_INPUT:
            data = sys.stdin.buffer.read(MAX_CHALLENGE_BYTES + 1)
        elif challenge_file is not None:
            with challenge_file.open("rb") as file:
                data = file.read(MAX_CHALLENGE_BYTES + 1)
        else:
            raise UsageError("give the challenge with --challenge-file or --challenge")
    except OSError as error:
        source = "from standard input" if challenge == STANDARD_INPUT else str(challenge_file)
        raise UsageError(f"cannot read the challenge {source}: {error.strerror}") from None
    if len(data) > MAX_CHALLENGE_BYTES:
        raise UsageError("the challenge is longer than a market's challenge can be")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        raise UsageError("the challenge is not UTF-8 text") from None
