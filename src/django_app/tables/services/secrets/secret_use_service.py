from collections.abc import Iterable
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass, field
from functools import cached_property

from rbac.access.effective import EffectivePermissions
from rbac.access.entity_permissions.registry import kind_for_model
from rbac.access.entity_permissions.resolver import EntityPermissionResolver
from rbac.access.resolver import PermissionResolver
from rbac.exceptions import OrgMembershipRequiredError
from rbac.models.enums import Permission, ResourceType
from rest_framework.exceptions import NotFound
from rest_framework.relations import PrimaryKeyRelatedField
from tables.models import Secret
from tables.services.secrets.exceptions import SecretUseDeniedError
from tables.services.secrets.linked_ids import linked_ids
from tables.services.secrets.pinned_principal_rules import (
    NOT_REFERENCEABLE,
    may_reference_marker_names,
    pinned_principal_of_user,
)
from tables.services.secrets.secret_resolver import extract_secret_marker_names
from utils.logger import logger

_DENIED = (
    'Changing the secrets referenced here requires the "Use" permission on '
    "Secrets. The existing selection was left unchanged. Ask an organization "
    "admin to grant it."
)

_DESTINATION_DENIED = (
    'Changing where this sends its secrets requires the "Use" permission on '
    "Secrets. The existing value was left unchanged. Ask an organization admin "
    "to grant it."
)

_CODE_DENIED = (
    'Changing code that reads secrets, or what it runs with, requires the "Use" '
    "permission on Secrets. The existing value was left unchanged. Ask an organization "
    "admin to grant it."
)


class _SecretPermissions:
    """What one actor may do on each secret of its organization, and the write it is checking.

    Nothing is read until a check needs it. Then the actor's role is resolved once and
    the secrets are read once, with the actor's actions on each: every check of a
    request, or of a copy, is answered from that one read. A secret in the recycle bin
    is among them, as the rows that link to it keep the link until it is purged; a
    system secret never is.

    A write is checked as a whole inside `one_write`: every check of it runs before a
    refusal for lacking Use is raised, so that refusal names the secrets of all its
    fields and rows, and never comes before the answer for a secret out of sight.
    """

    def __init__(self, user, org_id: int | None):
        self._user = user
        self._org_id = org_id
        self._kind = kind_for_model(Secret)
        self._open_writes = 0
        # Per check that lacked Use: the secrets, and the refusal to fall back on.
        self._deferred: list[tuple[list[int], Exception]] = []

    @cached_property
    def _effective(self) -> EffectivePermissions | None:
        # Without an organization there is no secret to hold an action on.
        if self._org_id is None:
            return None
        try:
            return PermissionResolver().resolve(user=self._user, org_id=self._org_id)
        except OrgMembershipRequiredError:
            return None

    @cached_property
    def _entity_permissions(self) -> EntityPermissionResolver:
        return EntityPermissionResolver(self._effective, self._org_id)

    @cached_property
    def _secrets(self) -> dict[int, Secret]:
        if self._effective is None:
            return {}
        # NOTE: rows in the recycle bin are read on purpose, against the resolver's own
        # rule that a binned item has no actions: code keeps its link to a binned
        # secret, and changing that code is judged by the rule the secret keeps.
        # NOTE: reads every secret of the organization once per actor. Ask for the
        # referenced ids and names only if an organization ever holds so many secrets
        # that this read shows up.
        rows = self._entity_permissions.with_actions(
            self._kind, Secret.all_objects.only("name", "active")
        )
        return {secret.pk: secret for secret in rows}

    @property
    def acts_in_the_organization(self) -> bool:
        """Whether the actor may act in the organization at all; without it nothing below holds."""
        return self._effective is not None

    @property
    def may_name_absent_secrets(self) -> bool:
        """Whether a header marker may carry a name that names no secret the actor may view.

        Such a name is one no secret has, or one of a secret the actor cannot view. The
        two are never told apart, so both are refused when the marker is written. Only
        an actor that holds Use on every secret by default, and whose role takes no
        rule on a single secret, may write one, as before per-item rules existed.

        NOTE: this is decided when the marker is written, and only then. A marker binds
        by name when a run starts, so a marker written for a secret the actor may use
        binds to whichever secret has that name later: once the first is binned or
        purged, a secret another role creates under the name is sent instead, hidden
        from the writer or not. Nothing here prevents that.
        """
        return (
            self.acts_in_the_organization
            and not self._effective.has_entity_rules
            and self._effective.can_by_default(ResourceType.SECRETS.value, Permission.USE)
        )

    @property
    def may_use_some(self) -> bool:
        """Whether the actor holds Use on some secret, or on new ones."""
        return self.acts_in_the_organization and self._effective.can(
            ResourceType.SECRETS.value, Permission.USE
        )

    def not_viewable(self, secret_ids: Iterable[int]) -> list[int]:
        """Return the ids that are no secret the actor may view, in the order given."""
        return [
            secret_id for secret_id in secret_ids if not self._holds(secret_id, Permission.READ)
        ]

    def viewable_named(self, names: Iterable[str]) -> tuple[list[int], set[str]]:
        """Split marker names into the secrets they name and the names that name none.

        A name binds to the live secret of that name, so one in the recycle bin names
        none; nor does a secret the actor cannot view.
        """
        ids_by_name = {
            secret.name: secret_id
            for secret_id, secret in self._secrets.items()
            if secret.active and self._holds(secret_id, Permission.READ)
        }
        names = set(names)
        return [ids_by_name[name] for name in sorted(names & set(ids_by_name))], names - set(
            ids_by_name
        )

    def lacking_use(self, secret_ids: Iterable[int]) -> list[int]:
        """Return the secrets the actor lacks Use on, each once, in the order given."""
        return [
            secret_id
            for secret_id in dict.fromkeys(secret_ids)
            if not self._holds(secret_id, Permission.USE)
        ]

    def are_live(self, secret_ids: Iterable[int]) -> bool:
        """Return whether none of these secrets, all read here, is in the recycle bin."""
        return all(self._secrets[secret_id].active for secret_id in secret_ids)

    def refuse_use(self, secret_ids: list[int], *, unnamed: Exception) -> None:
        """Refuse Use on live secrets the actor may view: now, or when the write being checked ends.

        Raises:
            EntityPermissionDeniedError: No write is being checked as a whole; names
                the secrets.
            unnamed: Likewise, when the actor's rules changed since they were read, so
                that a secret can no longer be named to it.
        """
        if self._open_writes:
            self._deferred.append((secret_ids, unnamed))
        else:
            self._refuse(secret_ids, unnamed=unnamed)

    @contextmanager
    def one_write(self):
        """Check one write as a whole: refuse it for lacking Use once, when the block ends.

        Every check made inside runs first. Any of them may still raise, and what it
        raises wins: nothing is refused here when the block ends with an exception. A
        block inside another is part of the outer write.
        """
        self._open_writes += 1
        try:
            yield
        except BaseException:
            if self._open_writes == 1:
                self._deferred.clear()
            raise
        finally:
            self._open_writes -= 1
        if not self._open_writes and self._deferred:
            deferred, self._deferred = self._deferred, []
            self._refuse(
                [secret_id for secret_ids, _ in deferred for secret_id in secret_ids],
                unnamed=deferred[0][1],
            )

    def _refuse(self, secret_ids: list[int], *, unnamed: Exception) -> None:
        try:
            self._entity_permissions.assert_can(
                self._kind, secret_ids, Permission.USE, not_found=NotFound()
            )
        except NotFound:
            raise unnamed from None

    def _holds(self, secret_id: int, action: Permission) -> bool:
        secret = self._secrets.get(secret_id)
        return secret is not None and self._entity_permissions.can(self._kind, secret, action)


@dataclass(frozen=True)
class SecretActor:
    """Who is writing, and in which organization their actions on secrets are looked up.

    Attributes:
        permissions: What the actor may do on the organization's secrets. Resolved and
            read on first need and kept for the actor's life, as rights do not change
            within a request: a bulk save of many rows resolves once and reads the
            secrets once.
    """

    user: object
    org_id: int | None
    permissions: _SecretPermissions = field(init=False, compare=False, repr=False)

    def __post_init__(self):
        object.__setattr__(self, "permissions", _SecretPermissions(self.user, self.org_id))

    @classmethod
    def for_user(cls, user, org_id: int | None) -> "SecretActor | None":
        """Return the actor for `user` writing in `org_id`, or None when there is no user.

        For writes made outside a request's own serializer checks (a copy, a version
        restore).
        """
        return cls(user=user, org_id=org_id) if user is not None else None

    @property
    def principal(self):
        """The pinned-org principal (a plugin's service account) writing, or None for a person.

        Raises:
            IncompletePluginCredentialError: The user carries the plugin-credential flag without
                implementing `PinnedOrgPrincipal`.
        """
        return pinned_principal_of_user(self.user)


def principal_of(actor: SecretActor | None):
    """The pinned-org principal writing, or None for a person or no actor."""
    return actor.principal if actor is not None else None


class SecretUseService:
    """Decides which secrets a write starts to use, and denies it when the actor lacks Use on one.

    Every check compares the persisted value with the value after the write, so a
    resend of what is already stored needs nothing, even after the actor lost Use on,
    or sight of, a secret the row references. Use is asked per secret: on each secret
    the write starts to reference, and on each secret a row carries when the write
    changes where it sends them or the code that reads them.

    A secret the actor cannot view is never told apart from one that does not exist: a
    new reference to it is refused in the words of the field for an id that does not
    exist, any other use of it with the check's own message, which names no secret.
    Either is raised at once. A secret the actor can view and lacks Use on is named in
    an `EntityPermissionDeniedError`; inside `one_write` that refusal waits until every
    check of the write ran, so it names them all and never comes before the answer for
    a secret out of sight. An actor that may act on no secret of the organization (no
    actor, no membership, no organization) is refused with the check's own message.

    A pinned-org principal is held to more: every secret the row references after the
    write, changed or not, must be one it may reference (`pinned_principal_rules`).
    Knows nothing about requests or serializers: callers pass plain values and let
    SecretUseDeniedError propagate to the exception handler, or render it in their own
    shape (bulk save).
    """

    def one_write(self, actor: SecretActor | None):
        """Return a context manager that checks one write of `actor` as a whole.

        Inside it a refusal for lacking Use is not raised by the check that finds it
        but once, when the block ends without another exception; see
        `_SecretPermissions.one_write`. Every `check_<entity>_write` is one write by
        itself; a caller that checks several rows for one save (the flow bulk save)
        opens it around them all, and must leave it before it writes anything.

        Raises:
            EntityPermissionDeniedError: On leaving the block, when checks inside it
                found secrets `actor` may view and lacks Use on; names them all.
        """
        return actor.permissions.one_write() if actor is not None else nullcontext()

    def may_use(self, actor: SecretActor | None, secrets) -> bool:
        """Return whether `actor` holds Use on every one of `secrets`.

        No actor or no membership is False.

        Args:
            secrets: The secrets asked about, in any form `linked_ids` takes; binned
                ones are judged by the rule they keep.
        """
        permissions = self._permissions_of(actor)
        if permissions is None:
            return False
        return not permissions.lacking_use(linked_ids(secrets))

    def may_use_some_secret(self, actor: SecretActor | None) -> bool:
        """Return whether `actor` holds Use on at least one secret, or on new ones.

        The gate for a request that names no single secret yet; ask `may_use` about each.
        """
        permissions = self._permissions_of(actor)
        return permissions is not None and permissions.may_use_some

    def may_view(self, actor: SecretActor | None, secret_id: int) -> bool:
        """Return whether `actor` may view the secret; no actor or no membership is False."""
        permissions = self._permissions_of(actor)
        return permissions is not None and not permissions.not_viewable([secret_id])

    def viewable_marker_names(self, actor: SecretActor | None, names: Iterable[str]) -> set[str]:
        """Return those of `names` that name a live secret `actor` may view.

        What a marker `actor` writes may name. Any other name is one no secret has or
        one of a secret out of the actor's sight, and the two must be answered alike.
        """
        permissions = self._permissions_of(actor)
        if permissions is None:
            return set()
        names = set(names)
        return names - permissions.viewable_named(names)[1]

    def check_references(
        self, actor: SecretActor | None, *, field_path: tuple[str, ...], current, incoming
    ) -> None:
        """Require Use on each secret `incoming` links to and `current` does not.

        Keeping or removing a link needs nothing. `current` is what this field links
        to now. Pass more than the field's own links only for fields that hand their
        secrets to the same place: a secret moved between two such fields reaches
        nothing new, while one moved to a field with another destination, or to other
        code, is a new reference there.

        Args:
            current: What the field links to now: None, a row, a pk, a related manager
                (binned rows count) or an iterable of rows or pks.
            incoming: What the field will link to after the write, in any of the same forms.

        Raises:
            SecretUseDeniedError: A newly linked secret is not one `actor` may view
                (worded like the field's own "does not exist"), or `actor` is a
                pinned-org principal and may not reference every secret of `incoming`.
            EntityPermissionDeniedError: `actor` may view every newly linked secret
                and lacks Use on some.
        """
        current_ids = linked_ids(current)
        added_ids = [
            secret_id for secret_id in _ids_in_order(incoming) if secret_id not in current_ids
        ]
        if added_ids:
            self._require_use(
                actor,
                field_path=field_path,
                message=_DENIED,
                secret_ids=added_ids,
                hidden_answers_as_missing=True,
            )
        principal = principal_of(actor)
        if principal is not None and not principal.may_reference_secrets(linked_ids(incoming)):
            raise SecretUseDeniedError(field_path=field_path, message=NOT_REFERENCEABLE)

    def check_markers(
        self,
        actor: SecretActor | None,
        *,
        field_path: tuple[str, ...],
        current_headers,
        incoming_headers,
    ) -> None:
        """Require Use on each secret a header dict starts to name in an `epicstaff_secret(<name>)` marker.

        A marker makes a run send that secret's sealed value, so adding one is a secret
        reference. Keeping or removing markers is free, so a caller without Use can
        still edit the rest of the resource. A new name that names no secret the actor
        may view is refused, whether no secret has it or a hidden one does
        (`_SecretPermissions.may_name_absent_secrets` says who may still write it).

        A pinned-org principal is also checked on every write, whatever it changes:
        every marker of `incoming_headers` must name a secret it may reference
        (`may_reference_marker_names`).

        Raises:
            SecretUseDeniedError: A new marker names no secret `actor` may view, or
                `actor` is a pinned-org principal and a marker names a secret it may
                not reference.
            EntityPermissionDeniedError: `actor` may view every newly named secret and
                lacks Use on some.
        """
        incoming_names = extract_secret_marker_names(incoming_headers)
        added_names = incoming_names - extract_secret_marker_names(current_headers)
        if added_names:
            self._require_use(
                actor, field_path=field_path, message=_DENIED, secret_marker_names=added_names
            )
        principal = principal_of(actor)
        if principal is not None and not may_reference_marker_names(
            principal=principal, names=incoming_names
        ):
            raise SecretUseDeniedError(field_path=field_path, message=NOT_REFERENCEABLE)

    def check_destination(
        self,
        actor: SecretActor | None,
        *,
        field_path: tuple[str, ...],
        secret_ids,
        secret_marker_names=frozenset(),
        current,
        incoming,
    ) -> None:
        """Require Use on each secret a row carries when it changes where it sends requests.

        Pointing a row that carries a secret at a host the caller picks sends that
        secret there, which is a use of it. A row that carries no secret may change
        its destination freely.

        Args:
            secret_ids: The secrets the row references after the write.
            secret_marker_names: The names its header markers name after the write.
            current: The destination now: a value, or a tuple of values when the
                destination is made of several fields. None and "" are the same.
            incoming: The destination after the write, in the same form.

        Raises:
            SecretUseDeniedError: The destination changes and the row carries a secret
                `actor` may not view, or a marker of it names none `actor` may view.
            EntityPermissionDeniedError: The destination changes, `actor` may view
                every secret the row carries and lacks Use on some.
        """
        if not secret_ids and not secret_marker_names:
            return
        if _normalize_destination(current) == _normalize_destination(incoming):
            return
        self._require_use(
            actor,
            field_path=field_path,
            message=_DESTINATION_DENIED,
            secret_ids=sorted(secret_ids),
            secret_marker_names=secret_marker_names,
        )

    def check_code(
        self,
        actor: SecretActor | None,
        *,
        field_path: tuple[str, ...],
        secret_ids,
        current,
        incoming,
    ) -> None:
        """Require Use on each secret code declares when what it runs, or runs with, changes.

        The declared secrets are handed to the code at run time, so changing the code,
        its inputs or its environment is a use of them. Code that declares no secret
        after the write changes freely. A pinned-org principal must also be allowed to
        reference every one of `secret_ids`.

        Args:
            secret_ids: The secrets the code declares after the write, binned ones included.
            current: The field's persisted value.
            incoming: Its value after the write.

        Raises:
            SecretUseDeniedError: The value changes and the code declares a secret
                `actor` may not view, or `actor` is a pinned-org principal that may
                not reference one of `secret_ids`.
            EntityPermissionDeniedError: The value changes, `actor` may view every
                declared secret and lacks Use on some.
        """
        if not secret_ids or current == incoming:
            return
        self._require_use(
            actor, field_path=field_path, message=_CODE_DENIED, secret_ids=sorted(secret_ids)
        )
        principal = principal_of(actor)
        if principal is not None and not principal.may_reference_secrets(frozenset(secret_ids)):
            raise SecretUseDeniedError(field_path=field_path, message=NOT_REFERENCEABLE)

    def check_value_change(self, actor: SecretActor | None, *, secret_id: int) -> None:
        """Limit a pinned-org principal to changing a secret it may reference.

        secrets:UPDATE alone gates a value change (the view checks it); USE is not
        required.

        Raises:
            SecretUseDeniedError: `actor` is a pinned-org principal that may not
                reference the secret.
        """
        principal = principal_of(actor)
        if principal is not None and not principal.may_reference_secrets(frozenset({secret_id})):
            raise SecretUseDeniedError(field_path=("value",), message=NOT_REFERENCEABLE)

    @staticmethod
    def _permissions_of(actor: SecretActor | None) -> _SecretPermissions | None:
        """What `actor` may do on its organization's secrets; None when it may act on none."""
        if actor is None or not actor.permissions.acts_in_the_organization:
            return None
        return actor.permissions

    def _require_use(
        self,
        actor: SecretActor | None,
        *,
        field_path: tuple[str, ...],
        message: str,
        secret_ids: Iterable[int] = (),
        secret_marker_names: Iterable[str] = (),
        hidden_answers_as_missing: bool = False,
    ) -> None:
        """Require Use on each of the secrets, given by id or named by a marker.

        A secret the actor cannot view is raised at once, so nothing is told about the
        others then: it answers with `message`, or like an id that does not exist when
        `hidden_answers_as_missing`. Lacking Use on a secret in view is refused through
        `_SecretPermissions.refuse_use`, which may wait for the end of the write.
        """
        refusal = SecretUseDeniedError(field_path=field_path, message=message)
        permissions = self._permissions_of(actor)
        if permissions is None:
            if actor is None:
                logger.warning(
                    "SecretUseService denied '{}': no actor, so Use on secrets cannot be resolved.",
                    ".".join(field_path),
                )
            raise refusal
        secret_ids = list(secret_ids)
        hidden_ids = permissions.not_viewable(secret_ids)
        if hidden_ids and hidden_answers_as_missing:
            raise SecretUseDeniedError(
                field_path=field_path,
                message=_does_not_exist(hidden_ids[0]),
                code="does_not_exist",
            )
        named_ids, absent_names = permissions.viewable_named(secret_marker_names)
        if hidden_ids or (absent_names and not permissions.may_name_absent_secrets):
            raise refusal
        lacking = permissions.lacking_use([*secret_ids, *named_ids])
        if not lacking:
            return
        # A secret in the recycle bin is named to nobody, so it is refused like one out of sight.
        if not permissions.are_live(lacking):
            raise refusal
        permissions.refuse_use(lacking, unnamed=refusal)


def _ids_in_order(value) -> list:
    """The pks `value` links to, each once: in the order a request listed them, else ascending."""
    if isinstance(value, (list, tuple)):
        return list(dict.fromkeys(getattr(item, "pk", item) for item in value))
    return sorted(linked_ids(value))


def _does_not_exist(secret_id: int) -> str:
    """What a serializer's related field says of an id that does not exist."""
    return PrimaryKeyRelatedField.default_error_messages["does_not_exist"].format(
        pk_value=secret_id
    )


def _normalize_destination(value):
    # An omitted, null and empty destination all mean "the provider's default".
    if isinstance(value, tuple):
        return tuple(None if item == "" else item for item in value)
    return None if value == "" else value


secret_use_service = SecretUseService()
