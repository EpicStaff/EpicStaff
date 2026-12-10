from collections.abc import Sequence
from dataclasses import dataclass

from django.conf import settings
from epicstaff_plugin.package_layout import PackageArchive
from epicstaff_plugin.signing import (
    InvalidPackageSignatureError,
    SignatureVerdict,
    TrustedKey,
    evaluate_package_signature,
    parse_trusted_keys,
)

from plugins.exceptions import InvalidSignatureError


@dataclass(frozen=True)
class SignatureJudgement:
    """A package's signature verdict, and the `RW...` public key that made it Trusted.

    `signer_public_key` is set exactly when the verdict is Trusted: it is the key that verified,
    taken from the keys the package was judged with, so the plugin node can check the signature
    again with the same key whatever those keys are later.
    """

    verdict: SignatureVerdict
    signer_public_key: str | None


def deployment_trusted_keys() -> list[TrustedKey]:
    """The keys in PLUGINS_TRUSTED_SIGNING_KEYS: what makes an uploaded package Trusted."""
    # The plugins.E004 start-up check has already refused malformed entries.
    return parse_trusted_keys(settings.PLUGINS_TRUSTED_SIGNING_KEYS)


def judge_package_signature(
    package: PackageArchive, trusted_keys: Sequence[TrustedKey]
) -> SignatureJudgement:
    """Decide whether a package is Trusted with `trusted_keys`, and by which of them.

    The keys are the caller's choice (`PackageProvenance.trusted_keys`): the deployment's for
    an upload, the source's pinned keys for a package from a market.

    Raises:
        InvalidSignatureError: The package is signed, but the signature names another package
            or does not verify with the trusted key it claims.
    """
    manifest = package.manifest
    try:
        verdict = evaluate_package_signature(
            package.contents, manifest.id, manifest.version, package.signature, trusted_keys
        )
    except InvalidPackageSignatureError as error:
        raise InvalidSignatureError(detail=f"The package signature is invalid: {error}.") from None
    signer = next(
        (
            key
            for key in trusted_keys
            if verdict.trust == "trusted" and key.public_key.display_id == verdict.key_id
        ),
        None,
    )
    return SignatureJudgement(
        verdict=verdict, signer_public_key=signer.public_key.to_text() if signer else None
    )
