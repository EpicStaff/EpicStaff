"""Bind imported Python code to the target organization's secrets, by the names the file gives.

An export carries a code's secret bindings as names only (`python_code.secret_names`):
ids mean nothing in another organization and values never leave it. An import binds
each name to the target organization's live secret of that name. A name the
organization lacks gets a placeholder secret when the importer may create secrets; every
name left unbound is reported with the reason, so the importer knows which secrets to
set before the code runs. The import result lists the secrets the import created or
bound under the `Secret` entity type, like every other entity type of the summary.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError, transaction
from rbac.authorship import resolve_author
from rbac.authorship.last_edit import record_last_edit
from rbac.models.enums import Permission, ResourceType
from src.shared.models import UserAction
from tables.models import PythonCode, Secret
from tables.models.base_models import without_internal_rows
from tables.services.secrets.pinned_principal_rules import pinned_principal_of_user
from tables.services.secrets.secret_service import secret_service
from tables.validators.secret_name_validator import validate_secret_name
from user_audit.actor import Actor
from user_audit.recorder import record_user_action

# The value of a secret an import creates for a name the organization lacked. Not a
# working credential: the code fails visibly until someone sets the real value.
PLACEHOLDER_SECRET_VALUE = "replace-me"

_MAX_SECRET_NAME_LENGTH = Secret._meta.get_field("name").max_length

# The import result's key for the secrets an import bound, beside the entity types of
# `IDMapper.get_detailed_summary`.
SECRET_SUMMARY_KEY = "Secret"


class MissingSecretReason(StrEnum):
    """Why a name the file gives was left unbound."""

    NOT_FOUND = "not_found"
    IN_RECYCLE_BIN = "in_recycle_bin"
    INVALID_NAME = "invalid_name"
    NOT_REFERENCEABLE = "not_referenceable"


class SecretOutcome(StrEnum):
    """What an import would do with one name, as `SecretDeclarationBinder.preview` tells it.

    A name left unbound takes the value of its MissingSecretReason, so the review and
    the import's `missing_secrets` give one reason the same value.
    """

    BOUND = "bound"
    CREATED = "created"
    NOT_FOUND = MissingSecretReason.NOT_FOUND.value
    IN_RECYCLE_BIN = MissingSecretReason.IN_RECYCLE_BIN.value
    INVALID_NAME = MissingSecretReason.INVALID_NAME.value
    NOT_REFERENCEABLE = MissingSecretReason.NOT_REFERENCEABLE.value


class _PlaceholderDue:
    """No secret holds the name and the importer may create one: a placeholder is due."""


_PLACEHOLDER_DUE = _PlaceholderDue()

_Decision = Secret | MissingSecretReason | _PlaceholderDue


@dataclass(frozen=True)
class SecretBindingOwner:
    """The node or tool whose code is bound, as `missing_secrets` names it.

    Attributes:
        entity_type: The owner's EntityType value.
        name: The owner's node name, or the tool's name.
        field: The owner's PythonCode field (`python_code`, `pre_python_code`, ...).
    """

    entity_type: str
    name: str | None
    field: str


class SecretDeclarationBinder:
    """Resolve secret names in one organization and bind imported code to them.

    One binder serves one import, so a name is resolved (and its placeholder created)
    once however many codes name it, and `outcome()` lists every secret created or reused
    and every name left unbound across the whole import.

    A name is bound only to a live, non-system secret of the target organization. A name
    held only by a secret in the recycle bin creates nothing: a restore of that secret
    would collide with the placeholder's name. A pinned-org principal (a plugin's service
    account) never creates a secret here and binds only secrets it may reference.

    An importer who may not read secrets learns from `missing_secrets` only what it could
    learn by saving the code through the API: every unbound name it gives is `not_found`,
    never `in_recycle_bin` or `not_referenceable`. Otherwise guessed names in a file would
    tell it which secrets sit in the recycle bin (a list that needs secrets:READ) or which
    live secrets a plugin did not create.

    A placeholder is created inside the import's transaction, so another request creating
    a secret of the same name waits until the import commits or rolls back. When another
    request created that name first, the import binds that request's secret instead: it
    already existed when this import bound it, so it is reported as reused, never as
    created, and recorded as no user action.
    """

    def __init__(
        self,
        *,
        org_id: int,
        user,
        may_create: bool,
        may_read: bool,
        actor: Actor | None = None,
    ):
        """Build the binder of one import into `org_id`.

        Args:
            org_id: The organization the import writes into; every secret lookup and
                every placeholder is scoped to it.
            user: The importer: authors the placeholders and is their last editor.
            may_create: Whether the importer may create secrets. Ignored for a pinned-org
                principal, which never creates one.
            may_read: Whether the importer may read secrets. Without it, a name held by
                a secret the importer cannot bind is reported as `not_found`, so the
                report does not reveal that the secret exists.
            actor: Who the placeholders' `created` user-action records name; None names
                the caller of the request being served (see `record_user_action`).
        """
        self._org_id = org_id
        self._user = user
        self._principal = pinned_principal_of_user(user)
        self._may_create = may_create and self._principal is None
        self._may_read = may_read
        self._actor = actor
        self._resolved: dict[str, Secret | MissingSecretReason] = {}
        # Keyed by pk, so a secret bound by many codes is listed once.
        self._created_secrets: dict[int, Secret] = {}
        self._reused_secrets: dict[int, Secret] = {}
        self._missing_secrets: list[dict] = []

    @classmethod
    def for_import(
        cls, *, org_id: int, user, effective_permissions, actor: Actor | None = None
    ) -> "SecretDeclarationBinder":
        """Return the binder of an import run with `effective_permissions`.

        `effective_permissions=None` is a trusted internal caller: it binds the names
        that resolve, creates nothing and is told every precise reason.
        """
        may_create = effective_permissions is not None and effective_permissions.can(
            ResourceType.SECRETS, Permission.CREATE
        )
        may_read = effective_permissions is None or effective_permissions.can(
            ResourceType.SECRETS, Permission.READ
        )
        return cls(org_id=org_id, user=user, may_create=may_create, may_read=may_read, actor=actor)

    @property
    def creates_missing_secrets(self) -> bool:
        """Whether a name no secret holds gets a placeholder (see `__init__`'s `may_create`)."""
        return self._may_create

    def resolve(self, names: Iterable[str]) -> None:
        """Decide every name not decided yet, creating a placeholder where one is due.

        `bind` resolves on its own. Call this first only to create the placeholders
        earlier than the binding: a copy-paste binds inside a block it rolls back, and a
        placeholder created there would be rolled back with it.

        One query for any number of new names, plus one insert per placeholder. For a
        pinned-org principal, also one query per live secret it has not been confirmed
        to own yet (`may_reference_secrets`).
        """
        pending = [name for name in dict.fromkeys(names) if name not in self._resolved]
        for name, decision in self._decide(pending).items():
            if decision is _PLACEHOLDER_DUE:
                self._resolved[name] = self._create_placeholder(name)
            else:
                self._resolved[name] = decision

    def preview(self, names: Iterable[str]) -> dict[str, SecretOutcome]:
        """Tell what an import would do with each of `names` right now, writing nothing.

        Decided by the same rules as `bind`, in the same organization. Each name maps to
        `bound` (a live secret holds it and would be bound), `created` (none does; a
        placeholder would be created) or the reason it would be left unbound for, masked
        for an importer who may not read secrets as `missing_secrets` is.

        One query for any number of names; for a pinned-org principal, also one query
        per live secret it has not been confirmed to own yet (`may_reference_secrets`).
        """
        outcomes = {}
        for name, decision in self._decide(list(dict.fromkeys(names))).items():
            if decision is _PLACEHOLDER_DUE:
                outcomes[name] = SecretOutcome.CREATED
            elif isinstance(decision, Secret):
                outcomes[name] = SecretOutcome.BOUND
            else:
                outcomes[name] = SecretOutcome(decision)
        return outcomes

    def _decide(self, names: list[str]) -> dict[str, _Decision]:
        """Decide each of the distinct `names` without writing.

        One query for all of them, plus `_referenceable_or_reason`'s for a pinned-org
        principal.
        """
        decisions: dict[str, _Decision] = {}
        valid_names = []
        for name in names:
            if self._is_valid_name(name):
                valid_names.append(name)
            else:
                decisions[name] = MissingSecretReason.INVALID_NAME
        if not valid_names:
            return decisions

        live: dict[str, Secret] = {}
        binned: set[str] = set()
        # Scoped to the target organization: a name held only by another organization
        # counts as not found. Never a system secret, even on a name match.
        candidates = without_internal_rows(
            Secret.all_objects.filter(org_id=self._org_id, name__in=valid_names)
        )
        for secret in candidates:
            if secret.active:
                live[secret.name] = secret
            else:
                binned.add(secret.name)

        for name in valid_names:
            if name in live:
                decisions[name] = self._referenceable_or_reason(live[name])
            elif name in binned:
                decisions[name] = self._reason_seen_by_importer(MissingSecretReason.IN_RECYCLE_BIN)
            elif self._may_create:
                decisions[name] = _PLACEHOLDER_DUE
            else:
                decisions[name] = MissingSecretReason.NOT_FOUND
        return decisions

    def bind(self, python_code: PythonCode, names: list[str], *, owner: SecretBindingOwner) -> None:
        """Set `python_code`'s secrets to the names that resolve; record the rest as missing.

        The code's bindings become exactly the resolved names, so code recreated by an
        import that replaces a flow carries the file's bindings and no others.
        """
        if not names:
            return
        unique_names = list(dict.fromkeys(names))
        self.resolve(unique_names)
        bound = []
        for name in unique_names:
            outcome = self._resolved[name]
            if isinstance(outcome, Secret):
                bound.append(outcome)
                if outcome.pk not in self._created_secrets:
                    self._reused_secrets.setdefault(outcome.pk, outcome)
            else:
                self._missing_secrets.append(
                    {
                        "entity_type": owner.entity_type,
                        "name": owner.name,
                        "field": owner.field,
                        "secret_name": name,
                        "reason": outcome.value,
                    }
                )
        python_code.secrets.set(bound)

    def outcome(self) -> dict:
        """Return the import result's secret keys: `missing_secrets` and `summary_entry()`."""
        return {"missing_secrets": self.missing_secrets(), **self.summary_entry()}

    def missing_secrets(self) -> list[dict]:
        """Return one `{"entity_type", "name", "field", "secret_name", "reason"}` per name left unbound.

        In the order the codes were bound.
        """
        return list(self._missing_secrets)

    def summary_entry(self) -> dict:
        """Return the import summary's `Secret` entry, or `{}` when no secret was created or bound.

        In the shape of an entity type of `IDMapper.get_detailed_summary`: `created`
        lists the placeholders this import created, in creation order; `reused` the
        distinct secrets that already existed and that some imported code was bound to,
        sorted by name. A secret is in one list only, and an item is only `{"id", "name"}`.
        """
        if not (self._created_secrets or self._reused_secrets):
            return {}
        created = list(self._created_secrets.values())
        reused = sorted(self._reused_secrets.values(), key=lambda secret: secret.name)
        return {
            SECRET_SUMMARY_KEY: {
                "total": len(created) + len(reused),
                "created": {"count": len(created), "items": _summary_items(created)},
                "reused": {"count": len(reused), "items": _summary_items(reused)},
            }
        }

    @staticmethod
    def _is_valid_name(name: str) -> bool:
        # The model's length limit is not part of validate_secret_name, and
        # secret_service.create does not run the model validators.
        if len(name) > _MAX_SECRET_NAME_LENGTH:
            return False
        # The Secrets API trims a name, so a secret with surrounding whitespace could
        # never be created or found there.
        if name != name.strip():
            return False
        try:
            validate_secret_name(name)
        except DjangoValidationError:
            return False
        return True

    def _referenceable_or_reason(self, secret: Secret) -> Secret | MissingSecretReason:
        if self._principal is None or self._principal.may_reference_secrets(frozenset({secret.pk})):
            return secret
        return self._reason_seen_by_importer(MissingSecretReason.NOT_REFERENCEABLE)

    def _reason_seen_by_importer(self, reason: MissingSecretReason) -> MissingSecretReason:
        # `reason` names an existing secret the importer cannot bind; only an importer
        # who may read secrets is told it exists (see the class docstring).
        return reason if self._may_read else MissingSecretReason.NOT_FOUND

    def _create_placeholder(self, name: str) -> Secret:
        try:
            # A savepoint, so losing a race on unique_secret_name_per_org leaves the
            # import's transaction usable.
            with transaction.atomic():
                secret = secret_service.create(
                    text=PLACEHOLDER_SECRET_VALUE,
                    org_id=self._org_id,
                    name=name,
                    created_by=resolve_author(self._user),
                )
        except IntegrityError:
            # Another request created a live secret of this name after `resolve` looked.
            # It may itself be another import's placeholder: the import that created it
            # lists it as created; this one, once it binds it, as reused.
            concurrent_secret = Secret.objects.filter(org_id=self._org_id, name=name).first()
            if concurrent_secret is None:
                raise
            return concurrent_secret
        record_last_edit(secret, self._user)
        record_user_action(
            action=UserAction.CREATED, org_id=self._org_id, target=secret, actor=self._actor
        )
        self._created_secrets[secret.pk] = secret
        return secret


def _summary_items(secrets: list[Secret]) -> list[dict]:
    return [{"id": secret.pk, "name": secret.name} for secret in secrets]


class NoSecretBinding:
    """The secret binder of a caller that re-links the code's secrets itself.

    Set as `IDMapper.secret_binder` by a version restore and by a flow created from a
    version: they rebuild the code from their own snapshot and restore its recorded
    secrets afterwards, so the snapshot's names are not bound and nothing is created.
    """

    def resolve(self, names: Iterable[str]) -> None:
        """Create nothing."""

    def bind(self, python_code: PythonCode, names: list[str], *, owner: SecretBindingOwner) -> None:
        """Bind nothing."""

    def outcome(self) -> dict:
        """Return the import result's secret keys: no name left unbound, no `Secret` entry."""
        return {"missing_secrets": []}

    def missing_secrets(self) -> list[dict]:
        """Return no name left unbound."""
        return []

    def summary_entry(self) -> dict:
        """Return no `Secret` entry."""
        return {}
