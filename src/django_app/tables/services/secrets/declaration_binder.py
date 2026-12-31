"""Decide the secret names an import file gives in the organization imported into.

A file carries secrets as names only: ids mean nothing in another organization and values
never leave it. Python code declares them (`python_code.secret_names`), and the import
binds the saved code to the target organization's live secrets of those names. A model
config or a python tool connection names them in the text of its values, as
`epicstaff_secret(<name>)` markers; that text is stored as it is and looked up when it is
used, so the import only makes sure that the secret exists. An entity that links a secret by
foreign key (a config's API key, a trigger's auth) gives its name, and the import links the
secret of that name to the entity it creates.

A name the organization lacks gets a placeholder secret when the importer may create
secrets; every other name is reported with the reason, so the importer knows which secrets
to set before the first run. The import result lists the secrets the import created or
found under the `Secret` entity type, like every other entity type of the summary.
"""

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from enum import StrEnum

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError, transaction
from rbac.access.entity_permissions.registry import kind_for_model
from rbac.access.entity_permissions.resolver import EntityPermissionResolver
from rbac.authorship import resolve_author
from rbac.authorship.last_edit import record_last_edit
from rbac.models.enums import Permission, ResourceType
from src.shared.models import UserAction
from tables.models import PythonCode, Secret
from tables.services.secrets.pinned_principal_rules import pinned_principal_of_user
from tables.services.secrets.secret_service import secret_service
from tables.validators.secret_name_validator import validate_secret_name
from user_audit.actor import Actor
from user_audit.recorder import record_user_action

# The value of a secret an import creates for a name the organization lacked. Not a
# working credential: what uses it fails visibly until someone sets the real value.
PLACEHOLDER_SECRET_VALUE = "placeholder-EDIT"

_MAX_SECRET_NAME_LENGTH = Secret._meta.get_field("name").max_length

# The import result's key for the secrets an import created or found, beside the entity types of
# `IDMapper.get_detailed_summary`.
SECRET_SUMMARY_KEY = "Secret"


class MissingSecretReason(StrEnum):
    """Why a name the file gives has no secret this import may use."""

    NOT_FOUND = "not_found"
    INVALID_NAME = "invalid_name"
    NOT_REFERENCEABLE = "not_referenceable"
    UNSUITABLE_VALUE = "unsuitable_value"


class SecretOutcome(StrEnum):
    """What an import would do with one name, as `SecretDeclarationBinder.preview` tells it.

    A name with no usable secret takes the value of its MissingSecretReason, so the review and
    the import's `missing_secrets` give one reason the same value. There is none for
    UNSUITABLE_VALUE: an outcome is given per name, and whether a secret's value can be used
    depends on what would link it. Such a name reads `bound` here.
    """

    BOUND = "bound"
    CREATED = "created"
    NOT_FOUND = MissingSecretReason.NOT_FOUND.value
    INVALID_NAME = MissingSecretReason.INVALID_NAME.value
    NOT_REFERENCEABLE = MissingSecretReason.NOT_REFERENCEABLE.value


class _PlaceholderDue:
    """No live secret holds the name and the importer may create one: a placeholder is due."""


_PLACEHOLDER_DUE = _PlaceholderDue()

_Decision = Secret | MissingSecretReason | _PlaceholderDue


@dataclass(frozen=True)
class SecretBindingOwner:
    """The entity whose field names secrets, as `missing_secrets` names it.

    Attributes:
        entity_type: The owner's EntityType value.
        name: The owner's name in the file: a node's name, a tool's, a config's, a surface's.
        field: The field naming them: a PythonCode field (`python_code`,
            `pre_python_code`, ...), the one whose text holds the markers
            (`extra_headers`, `connection`, `settings`), or the foreign key linking the
            secret (`api_key_secret`, `auth_secret`, ...).
    """

    entity_type: str
    name: str | None
    field: str


class SecretDeclarationBinder:
    """Decide secret names in one organization and bind imported code to them.

    One binder serves one import, so a name is resolved (and its placeholder created)
    once however many codes and markers name it, and `outcome()` lists every secret created
    or reused and every name left without one across the whole import. `bind` links a code
    object to its names; `link` finds the secret for an entity's foreign key; `require`
    decides the names markers give, which link nothing.

    A name counts only as a live, non-system secret of the target organization. A secret
    in the recycle bin does not count: a name only it holds is decided like a name nobody
    holds, and a restore renames it when its name is taken by then. A pinned-org principal
    (a plugin's service account) never creates a secret here and binds only secrets it may
    reference.

    Each live secret is decided for the importer: it is used only when the importer holds
    Use on it, and is `not_referenceable` when the importer may only view it. A secret the
    importer cannot view is `not_found`, never `not_referenceable` or `unsuitable_value`,
    like a name no secret has when the importer may not create one.

    A placeholder is created inside the import's transaction, so another request creating
    a secret of the same name waits until the import commits or rolls back. When another
    request created that name first, the import binds that request's secret instead, if it may use it: it
    already existed when this import bound it, so it is reported as reused, never as
    created, and recorded as no user action.
    """

    def __init__(
        self,
        *,
        org_id: int,
        user,
        may_create: bool,
        entity_permissions: EntityPermissionResolver | None = None,
        actor: Actor | None = None,
    ):
        """Build the binder of one import into `org_id`.

        Args:
            org_id: The organization the import writes into; every secret lookup and
                every placeholder is scoped to it.
            user: The importer: authors the placeholders and is their last editor.
            may_create: Whether the importer may create secrets. Ignored for a pinned-org
                principal, which never creates one.
            entity_permissions: What the importer may do on each secret. None is a
                trusted internal caller, which may use every secret of the organization.
            actor: Who the placeholders' `created` user-action records name; None names
                the caller of the request being served (see `record_user_action`).
        """
        self._org_id = org_id
        self._user = user
        self._principal = pinned_principal_of_user(user)
        self._may_create = may_create and self._principal is None
        self._entity_permissions = entity_permissions
        self._kind = kind_for_model(Secret)
        self._actor = actor
        self._resolved: dict[str, Secret | MissingSecretReason] = {}
        # Keyed by pk, so a secret named in many places is listed once.
        self._created_secrets: dict[int, Secret] = {}
        self._reused_secrets: dict[int, Secret] = {}
        self._missing_secrets: list[dict] = []

    @classmethod
    def for_import(
        cls, *, org_id: int, user, effective_permissions, actor: Actor | None = None
    ) -> "SecretDeclarationBinder":
        """Return the binder of an import run with `effective_permissions`.

        `effective_permissions=None` is a trusted internal caller: it uses the secrets
        that exist, creates nothing and is told every precise reason.

        A placeholder is due only for an importer whose permissions for new secrets hold
        Create, View and Use: the import links the placeholder, which needs Use on it.
        """
        if effective_permissions is None:
            return cls(org_id=org_id, user=user, may_create=False, actor=actor)
        return cls(
            org_id=org_id,
            user=user,
            may_create=all(
                effective_permissions.can_by_default(ResourceType.SECRETS.value, action)
                for action in (Permission.CREATE, Permission.READ, Permission.USE)
            ),
            entity_permissions=EntityPermissionResolver(effective_permissions, org_id),
            actor=actor,
        )

    @property
    def creates_missing_secrets(self) -> bool:
        """Whether a name no live secret holds gets a placeholder (see `__init__`'s `may_create`)."""
        return self._may_create

    def resolve(self, names: Iterable[str]) -> None:
        """Decide every name not decided yet, creating a placeholder where one is due.

        `bind`, `link` and `require` resolve on their own. Call this first only to create the
        placeholders earlier than the binding: a copy-paste binds inside a block it rolls
        back, and a placeholder created there would be rolled back with it.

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

        Decided by the same rules as in the import, in the same organization. Each
        name maps to `bound` (a live secret holds it and would be used), `created` (none
        does; a placeholder would be created) or the reason `missing_secrets` would give,
        masked in the same way for a secret the importer cannot view. A name is `bound`
        whatever the secret's value: only the import checks the value, per entity linking it.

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

        live_secrets = self._live_secrets_named(valid_names)
        for name in valid_names:
            if name in live_secrets:
                decisions[name] = self._referenceable_or_reason(live_secrets[name])
            elif self._may_create:
                decisions[name] = _PLACEHOLDER_DUE
            else:
                decisions[name] = MissingSecretReason.NOT_FOUND
        return decisions

    def _live_secrets_named(self, names: Iterable[str]) -> dict[str, Secret]:
        """The organization's live secrets of these names, by name, each with the importer's permissions on it."""
        # `objects`: live secrets only, and never a system secret, even on a name match.
        rows = Secret.objects.filter(org_id=self._org_id, name__in=names)
        if self._entity_permissions is not None:
            rows = self._entity_permissions.with_actions(self._kind, rows)
        return {secret.name: secret for secret in rows}

    def bind(self, python_code: PythonCode, names: list[str], *, owner: SecretBindingOwner) -> None:
        """Set `python_code`'s secrets to the names that resolve; record the rest as missing.

        The code's bindings become exactly the resolved names, so code recreated by an
        import that replaces a flow carries the file's bindings and no others.
        """
        if not names:
            return
        self.resolve(names)
        python_code.secrets.set(self._record_resolved(names, owner=owner))

    def link(
        self,
        name: str,
        *,
        owner: SecretBindingOwner,
        is_suitable: Callable[[Secret], bool] | None = None,
    ) -> Secret | None:
        """Return the secret `name` resolves to for `owner` to link, or None, recorded as missing.

        Args:
            is_suitable: Whether an existing secret's value can serve the link. One that
                cannot is not linked and not counted as reused: its reason is
                `unsuitable_value`. A placeholder is not asked about, as its value is
                there to be replaced.
        """
        self.resolve([name])
        outcome = self._resolved[name]
        if (
            isinstance(outcome, Secret)
            and is_suitable is not None
            and not outcome.is_placeholder
            and not is_suitable(outcome)
        ):
            self._record_missing(name, MissingSecretReason.UNSUITABLE_VALUE, owner=owner)
            return None
        return next(iter(self._record_resolved([name], owner=owner)), None)

    def require(self, named_secrets: Iterable[tuple[SecretBindingOwner, list[str]]]) -> None:
        """Make sure the secrets that stored text refers to by name exist, linking nothing.

        Each name is decided and reported as `bind` does it: a placeholder is created where
        one is due, a secret that already existed counts as reused, and a name left without
        one is listed in `missing_secrets` under its owner.

        Call it inside the import's transaction, before anything is imported: whether an
        entity is created or reused, it holds the same text, so its names count alike. One
        query for any number of names, besides what `resolve` tells.
        """
        named_secrets = list(named_secrets)
        self.resolve(name for _, names in named_secrets for name in names)
        for owner, names in named_secrets:
            self._record_resolved(names, owner=owner)

    def _record_resolved(self, names: list[str], *, owner: SecretBindingOwner) -> list[Secret]:
        """Return the secrets of the resolved `names`, recording what is reused or missing."""
        secrets = []
        for name in dict.fromkeys(names):
            outcome = self._resolved[name]
            if isinstance(outcome, Secret):
                secrets.append(outcome)
                if outcome.pk not in self._created_secrets:
                    self._reused_secrets.setdefault(outcome.pk, outcome)
            else:
                self._record_missing(name, outcome, owner=owner)
        return secrets

    def _record_missing(
        self, name: str, reason: MissingSecretReason, *, owner: SecretBindingOwner
    ) -> None:
        self._missing_secrets.append(
            {
                "entity_type": owner.entity_type,
                "name": owner.name,
                "field": owner.field,
                "secret_name": name,
                "reason": reason.value,
            }
        )

    def outcome(self) -> dict:
        """Return the import result's secret keys: `missing_secrets` and `summary_entry()`."""
        return {"missing_secrets": self.missing_secrets(), **self.summary_entry()}

    def missing_secrets(self) -> list[dict]:
        """Return one entry per name left without a secret, in the order the names were given.

        Each is `{"entity_type", "name", "field", "secret_name", "reason"}`.
        """
        return list(self._missing_secrets)

    def summary_entry(self) -> dict:
        """Return the import summary's `Secret` entry, or `{}` when no secret was created or found.

        In the shape of an entity type of `IDMapper.get_detailed_summary`: `created`
        lists the placeholders this import created, in creation order; `reused` the
        distinct secrets that already existed and that imported code was bound to, an
        imported entity links or a marker names, sorted by name. A secret is in one list
        only, and an item is only `{"id", "name"}`.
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
        if not self._holds(secret, Permission.READ):
            return MissingSecretReason.NOT_FOUND
        if self._holds(secret, Permission.USE) and (
            self._principal is None or self._principal.may_reference_secrets(frozenset({secret.pk}))
        ):
            return secret
        return MissingSecretReason.NOT_REFERENCEABLE

    def _holds(self, secret: Secret, action: Permission) -> bool:
        return self._entity_permissions is None or self._entity_permissions.can(
            self._kind, secret, action
        )

    def _create_placeholder(self, name: str) -> Secret | MissingSecretReason:
        try:
            # A savepoint, so losing a race on unique_secret_name_per_org leaves the
            # import's transaction usable.
            with transaction.atomic():
                secret = secret_service.create(
                    text=PLACEHOLDER_SECRET_VALUE,
                    org_id=self._org_id,
                    name=name,
                    is_placeholder=True,
                    created_by=resolve_author(self._user),
                )
        except IntegrityError:
            # Another request created a live secret of this name after `resolve` looked.
            # It may itself be another import's placeholder: the import that created it
            # lists it as created; this one, once it uses it, as reused.
            concurrent_secret = self._live_secrets_named([name]).get(name)
            if concurrent_secret is None:
                raise
            return self._referenceable_or_reason(concurrent_secret)
        record_last_edit(secret, self._user)
        record_user_action(
            action=UserAction.CREATED, org_id=self._org_id, target=secret, actor=self._actor
        )
        self._created_secrets[secret.pk] = secret
        return secret


def _summary_items(secrets: list[Secret]) -> list[dict]:
    return [{"id": secret.pk, "name": secret.name} for secret in secrets]


class NoSecretBinding:
    """The secret binder of a caller that re-links the secrets itself.

    Set as `IDMapper.secret_binder` by a version restore and by a flow created from a
    version: they rebuild the flow from their own snapshot and restore its recorded
    secrets afterwards, so the snapshot's names decide nothing and nothing is created.
    """

    def resolve(self, names: Iterable[str]) -> None:
        """Create nothing."""

    def bind(self, python_code: PythonCode, names: list[str], *, owner: SecretBindingOwner) -> None:
        """Bind nothing."""

    def link(
        self,
        name: str,
        *,
        owner: SecretBindingOwner,
        is_suitable: Callable[[Secret], bool] | None = None,
    ) -> None:
        """Link nothing."""

    def require(self, named_secrets: Iterable[tuple[SecretBindingOwner, list[str]]]) -> None:
        """Create and report nothing."""

    def outcome(self) -> dict:
        """Return the import result's secret keys: no missing name, no `Secret` entry."""
        return {"missing_secrets": []}

    def missing_secrets(self) -> list[dict]:
        """Return no missing name."""
        return []

    def summary_entry(self) -> dict:
        """Return no `Secret` entry."""
        return {}
