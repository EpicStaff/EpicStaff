"""Storage backend IAM policy builders for storage_credentials.

Two separate functions, never one with an `is_admin` flag: a temporary
(per-execution) service account must never inherit the admin statements an
org-level user needs to mint/revoke/list its own service accounts. A shared
builder with a boolean is exactly the kind of construction where one flipped
default silently escalates privilege.
"""

import json
import posixpath
from typing import Any

from django.conf import settings
from src.shared.models.storage_scope import StorageAction
from tables.services.machine_file_access.errors import MachineFileAccessTooLargeError
from tables.services.machine_file_access.file_access_entries import (
    CompiledFileAccess,
    is_normalized_path,
)

from storage_credentials.exceptions import CredentialScopeValidationError
from storage_credentials.resource_names import TRASH_DIRECTORY

# The storage backend treats add/remove/update-service-account as an always-on
# "self-service" capability of any service account acting for its own parent
# user -- independent of whether those actions appear in the account's
# Allow policy: a temporary account with only 3 S3 actions in Allow, and no
# admin:* action anywhere, could still mint (and even recursively re-mint) a
# sibling service account for itself. Only an explicit Deny blocks it.
_TEMPORARY_ACCOUNT_SELF_MINT_ACTIONS = [
    "admin:CreateServiceAccount",
    "admin:RemoveServiceAccount",
    "admin:UpdateServiceAccount",
]

_S3_OBJECT_ACTIONS = {
    StorageAction.READ: "s3:GetObject",
    StorageAction.WRITE: "s3:PutObject",
    StorageAction.DELETE: "s3:DeleteObject",
}

_LIST_BUCKET = "s3:ListBucket"
_EVERY_S3_ACTION = frozenset({*_S3_OBJECT_ACTIONS.values(), _LIST_BUCKET})

# IAM reads * and ? in a Resource or s3:prefix as wildcards, and ${...} as a policy variable.
_IAM_SPECIAL_SEQUENCES = ("*", "?", "${")


def _normalize_path(path: str) -> str:
    stripped = path.strip()
    normalized = posixpath.normpath(stripped) if stripped else ""
    if normalized in ("", "."):
        raise CredentialScopeValidationError(
            "A specific file or folder must be selected — storage-wide access isn't allowed."
        )
    if normalized.startswith(".."):
        raise CredentialScopeValidationError(f"This file path isn't allowed: '{path}'.")
    if any(sequence in normalized for sequence in _IAM_SPECIAL_SEQUENCES):
        org_relative_path = stripped.split("/", 1)[-1]
        raise CredentialScopeValidationError(
            "Files a flow uses can't have '*', '?' or '${' in their names. "
            f"Rename '{org_relative_path}'."
        )
    return f"{normalized}/*" if stripped.endswith("/") else normalized


def build_org_user_policy(bucket: str, org_prefix: str) -> dict[str, Any]:
    """Policy for the long-lived, org-level storage IAM user.

    Grants S3 access to its own `org_<id>/*` prefix plus the admin actions
    used to mint, revoke, and list service accounts. MinIO/RustFS cannot scope
    admin actions by resource, so this policy does not limit them to the org's
    own accounts. The real boundary is that only Django holds these credentials
    (a `system=True` Secret read only by `storage_credentials`), and Django
    already holds the storage root keys.
    """
    normalized_prefix = org_prefix.strip().rstrip("/")
    if not normalized_prefix:
        raise CredentialScopeValidationError(
            "This organization isn't set up for file storage yet. Please contact support."
        )

    resource = f"arn:aws:s3:::{bucket}/{normalized_prefix}/*"
    bucket_arn = f"arn:aws:s3:::{bucket}"
    prefix_condition = f"{normalized_prefix}/*"

    return {
        "Version": "2012-10-17",
        "Statement": [
            {
                "Effect": "Allow",
                "Action": ["s3:GetObject", "s3:PutObject", "s3:DeleteObject"],
                "Resource": [resource],
            },
            {
                "Effect": "Allow",
                "Action": ["s3:ListBucket"],
                "Resource": [bucket_arn],
                "Condition": {"StringLike": {"s3:prefix": [prefix_condition]}},
            },
            {
                "Effect": "Allow",
                "Action": ["s3:GetBucketLocation"],
                "Resource": [bucket_arn],
            },
            {
                "Effect": "Allow",
                "Action": [
                    "admin:CreateServiceAccount",
                    "admin:RemoveServiceAccount",
                    "admin:ListServiceAccounts",
                ],
                # A bare "*" is valid for MinIO (admin actions aren't
                # resource-scoped), but RustFS rejects it outright at
                # policy-creation time.
                # arn:aws:s3:::* is
                # accepted by both.
                "Resource": ["arn:aws:s3:::*"],
            },
        ],
    }


def build_temporary_policy(
    bucket: str, *, org_prefix: str, access: CompiledFileAccess, own_folders: set[str]
) -> dict[str, Any]:
    """Policy for a per-execution temporary service account.

    `org_prefix` must be non-empty: callers pass `org_storage_prefix(org_id)`, and
    `_plan_account` refuses a run without an organization before calling this.

    Every path, of `access` and of `own_folders`, is org-relative. This is the one place
    that places them under `org_prefix`, and it refuses any path that does not resolve
    to a key under it, or that lies in the org's recycle bin. `own_folders` are the run's
    own folders and get every action. Each entry of `access` gets exactly its actions, and
    nothing is added: READ maps to s3:GetObject, which opens a file by its key and lists
    nothing; LIST to ListBucket, on a folder only; WRITE to s3:PutObject; DELETE to
    s3:DeleteObject. A denied action becomes an explicit Deny of the same S3 actions on
    the entry's path, which storage applies over any Allow, so it also wins over an entry
    of a folder above it. The run's own folders are the exception: no deny narrows them
    (see `_without_denies_on_own_folders`). User code holds these credentials and can call
    S3 directly, so the policy is what enforces them.

    A single file gets no ListBucket entry, which keeps the policy small: its content is
    read by its key, without listing.

    The explicit Deny of the self-mint actions is not optional hardening -- without it,
    a leaked temporary credential could re-mint itself a replacement service
    account before revocation/TTL catches up, defeating the entire
    revocation mechanism this design relies on.

    The Deny statements on the org's recycle-bin folder are the guard for it: user code
    holds these credentials and can call S3 directly, and a Deny wins over any Allow
    above, even for a folder that contains it.

    Statements with the same actions are merged, because the storage backend rejects a
    policy over a size limit (see `_assert_policy_fits`).

    Raises:
        CredentialScopeValidationError: nothing is left to allow, or a path escapes the
            org prefix, is not written as normalization would write it (`..`, `.`, `//`),
            names the recycle bin, or holds an IAM wildcard or
            policy variable (`*`, `?`, `${`).
        MachineFileAccessTooLargeError: the policy exceeds the backend's size limit.
    """
    normalized_prefix = org_prefix.strip().strip("/")
    own_resources = {_resource_in_org(normalized_prefix, folder) for folder in own_folders}
    allowed_on: dict[str, frozenset[str]] = dict.fromkeys(own_resources, _EVERY_S3_ACTION)
    denied_on: dict[str, frozenset[str]] = {}
    for entry in access.entries:
        resource = _resource_in_org(normalized_prefix, entry.path)
        allowed_on[resource] = allowed_on.get(resource, frozenset()) | _s3_actions(
            entry.allowed_actions, resource
        )
        denied_on[resource] = denied_on.get(resource, frozenset()) | _s3_actions(
            entry.denied_actions, resource
        )
    denied_on = _without_denies_on_own_folders(allowed_on, denied_on, own_resources)
    if not any(allowed_on.values()):
        raise CredentialScopeValidationError("This run has no files it may use.")

    bucket_arn = f"arn:aws:s3:::{bucket}"
    trash_folders = [f"{normalized_prefix}/{TRASH_DIRECTORY}"]
    listable = _listed(allowed_on)
    # NOTE: a Deny on a folder's own prefixes stops listing it directly, but a
    # recursive listing (no delimiter) of an allowed folder above it still returns the
    # names, never the content, of what lies in it: an S3 policy cannot filter listing
    # results by key. Hiding the names needs a listing proxy in front of storage.
    unlistable = [
        prefix
        for resource in _listed(denied_on)
        for prefix in (resource, resource.removesuffix("/*"))
    ]

    statements = _object_statements("Allow", allowed_on, bucket_arn)
    if listable:
        statements.append(_listing_statement("Allow", listable, bucket_arn))
    statements += [
        {
            "Effect": "Allow",
            "Action": ["s3:GetBucketLocation"],
            "Resource": [bucket_arn],
        },
        {
            "Effect": "Deny",
            "Action": list(_TEMPORARY_ACCOUNT_SELF_MINT_ACTIONS),
            "Resource": ["arn:aws:s3:::*"],
        },
        {
            "Effect": "Deny",
            "Action": ["s3:GetObject", "s3:PutObject", "s3:DeleteObject"],
            # The bare key too: a file named .recycle-bin would block every key
            # under it on filesystem-backed stores.
            "Resource": [
                resource
                for folder in trash_folders
                for resource in (f"{bucket_arn}/{folder}", f"{bucket_arn}/{folder}/*")
            ],
        },
        _listing_statement(
            "Deny", [f"{folder}*" for folder in trash_folders] + unlistable, bucket_arn
        ),
    ]
    statements += _object_statements("Deny", denied_on, bucket_arn)
    policy = {"Version": "2012-10-17", "Statement": statements}
    _assert_policy_fits(policy)
    return policy


def _resource_in_org(org_prefix: str, path: str) -> str:
    """The resource of an org-relative `path`; refuses one that leaves the org or reaches its recycle bin.

    Fails closed: the path must be one normalization leaves as it is
    (`is_normalized_path`), because the ceiling judged the path as written and the
    resource must name exactly that; it must lie under `org_prefix`, so an empty path
    (the org root) is refused.
    """
    resource = _normalize_path(f"{org_prefix}/{path}")
    key = resource.removesuffix("/*")
    if (
        not is_normalized_path(path)
        or not key.startswith(f"{org_prefix}/")
        or key.removeprefix(f"{org_prefix}/").split("/", 1)[0] == TRASH_DIRECTORY
    ):
        raise CredentialScopeValidationError(f"This file path isn't allowed: '{path}'.")
    return resource


def _is_folder(resource: str) -> bool:
    return resource.endswith("/*")


def _s3_actions(actions: frozenset[StorageAction], resource: str) -> frozenset[str]:
    """The S3 actions of `actions` on one path; only LIST lists, and only a folder."""
    s3_actions = {
        s3_action for action, s3_action in _S3_OBJECT_ACTIONS.items() if action in actions
    }
    if _is_folder(resource) and StorageAction.LIST in actions:
        s3_actions.add(_LIST_BUCKET)
    return frozenset(s3_actions)


def _covers(resource: str, other: str) -> bool:
    """Whether `resource` is `other`, or a folder `other` lies in."""
    return resource == other or (_is_folder(resource) and other.startswith(resource[:-1]))


def _without_denies_on_own_folders(
    allowed_on: dict[str, frozenset[str]],
    denied_on: dict[str, frozenset[str]],
    own_resources: set[str],
) -> dict[str, frozenset[str]]:
    """Return the denies with the run's own folders taken out of them; may narrow `allowed_on`.

    The own folders are the run's workspace: no deny of the machine's file access narrows them.
    A deny inside one is dropped. Storage applies an explicit Deny over every Allow and
    cannot except a folder from it, so a deny on a folder above an own folder is dropped
    too, and each Allow it covers, other than an own folder's, loses the denied actions
    instead: what the deny covers stays unreachable, and the own folder stays usable.
    """
    kept: dict[str, frozenset[str]] = {}
    for resource, actions in denied_on.items():
        if any(_covers(own, resource) for own in own_resources):
            continue
        if not any(_covers(resource, own) for own in own_resources):
            kept[resource] = actions
            continue
        for allowed, allowed_actions in list(allowed_on.items()):
            # An Allow inside the deny loses the denied actions; one above it loses them
            # everywhere it reaches, also outside the deny: narrower than the lists say,
            # never wider. The own folders runs get lie one folder below the org root,
            # which no entry can name, so no Allow lies above such a deny; that case stays
            # handled because this policy is the enforcement boundary and takes any own
            # folders and entries.
            if allowed not in own_resources and (
                _covers(resource, allowed) or _covers(allowed, resource)
            ):
                allowed_on[allowed] = allowed_actions - actions
    return kept


def _listed(actions_on: dict[str, frozenset[str]]) -> list[str]:
    return sorted(resource for resource, actions in actions_on.items() if _LIST_BUCKET in actions)


def _object_statements(
    effect: str, actions_on: dict[str, frozenset[str]], bucket_arn: str
) -> list[dict[str, Any]]:
    """One statement per set of object actions, naming every resource that has exactly that set."""
    order = list(_S3_OBJECT_ACTIONS.values())
    resources_by_actions: dict[frozenset[str], list[str]] = {}
    for resource, actions in sorted(actions_on.items()):
        object_actions = actions & frozenset(order)
        if object_actions:
            resources_by_actions.setdefault(object_actions, []).append(f"{bucket_arn}/{resource}")
    return [
        {
            "Effect": effect,
            "Action": [action for action in order if action in actions],
            "Resource": resources,
        }
        for actions, resources in sorted(
            resources_by_actions.items(),
            key=lambda item: [order.index(action) for action in order if action in item[0]],
        )
    ]


def _listing_statement(effect: str, prefixes: list[str], bucket_arn: str) -> dict[str, Any]:
    return {
        "Effect": effect,
        "Action": [_LIST_BUCKET],
        "Resource": [bucket_arn],
        "Condition": {"StringLike": {"s3:prefix": prefixes}},
    }


def _assert_policy_fits(policy: dict[str, Any]) -> None:
    """Refuse a policy the storage backend would reject, before calling it.

    The backend answers an oversized policy with an error that retries cannot fix,
    which would surface as a misleading "try again shortly".
    """
    size = len(json.dumps(policy, separators=(",", ":")).encode())
    if size > settings.STORAGE_TEMPORARY_POLICY_MAX_BYTES:
        raise MachineFileAccessTooLargeError()
