from collections.abc import Iterable

from django.db.models import CharField, Exists, OuterRef, Q, QuerySet, Value
from django.db.models.functions import Coalesce, Lower, NullIf, Trim
from rbac.models import OrganizationUser
from tables.models.user import User, display_name_from_email

CANDIDATES_LIMIT = 50


def member_display_name(user: User) -> str:
    """How a member is named to others: the display name, else a name derived from the email.

    Never the raw email: the name reaches people who may not see members' emails (the
    decider on session messages, node output, the Approvals page and SSE events).
    """
    return _display_name(user.display_name, user.email)


def _display_name(display_name: str | None, email: str) -> str:
    return (display_name or "").strip() or display_name_from_email(email)


class OrgApproverDirectory:
    """The active members of one organization: the only users a Human approval node may list.

    A member is active while the membership exists and the user account is active.
    """

    def __init__(self, org_id: int):
        self._org_id = org_id

    def _active_memberships(self):
        return OrganizationUser.objects.filter(org_id=self._org_id, user__is_active=True)

    def candidates(self, search: str, *, limit: int = CANDIDATES_LIMIT) -> list[dict]:
        """Return the first `limit` active members as `{user_id, name, user__email}`.

        `name` is built by `member_display_name`, so a member is named the same here as on
        the node. Ordered by the display name, else the email, then the email; `search`
        matches the display name or the email, case-insensitive.
        """
        members = self._active_memberships().annotate(
            sort_name=Coalesce(
                NullIf(Trim("user__display_name"), Value("")),
                "user__email",
                output_field=CharField(),
            )
        )
        if search:
            members = members.filter(
                Q(sort_name__icontains=search) | Q(user__email__icontains=search)
            )
        rows = members.order_by("sort_name", "user__email").values(
            "user_id", "user__display_name", "user__email"
        )[:limit]
        return [
            {
                "user_id": row["user_id"],
                "name": _display_name(row["user__display_name"], row["user__email"]),
                "user__email": row["user__email"],
            }
            for row in rows
        ]

    def emails_of_active_members(self, user_ids: Iterable[int]) -> dict[int, str]:
        """Return `{user_id: email}` for the ids that are active members; the rest are left out."""
        user_ids = set(user_ids)
        if not user_ids:
            return {}
        return dict(
            self._active_memberships()
            .filter(user_id__in=user_ids)
            .values_list("user_id", "user__email")
        )

    def active_member_ids(self, user_ids: Iterable[int]) -> set[int]:
        """Return the ids among `user_ids` that are active members."""
        return set(self.emails_of_active_members(user_ids))

    def with_membership(self, users: QuerySet) -> QuerySet:
        """Annotate `users` with `is_org_member`, for `is_active_member` to read without a query."""
        return users.annotate(
            is_org_member=Exists(
                OrganizationUser.objects.filter(org_id=self._org_id, user_id=OuterRef("pk"))
            )
        )

    @staticmethod
    def is_active_member(user: User) -> bool | None:
        """Whether a user from `with_membership` is an active member; None when not annotated."""
        is_org_member = getattr(user, "is_org_member", None)
        if is_org_member is None:
            return None
        return is_org_member and user.is_active

    def active_members_among(self, users: Iterable[User]) -> list[User]:
        """Return the active members among `users`, in id order.

        Runs one query, or none when `users` come from `with_membership`.
        """
        users = sorted(users, key=lambda user: user.pk)
        if users and self.is_active_member(users[0]) is None:
            active_ids = self.active_member_ids(user.pk for user in users)
            return [user for user in users if user.pk in active_ids]
        return [user for user in users if self.is_active_member(user)]

    def active_member_ids_by_email(self, emails: Iterable[str]) -> dict[str, int]:
        """Return `{lowercased email: user_id}` for the emails of active members."""
        lowered = {email.lower() for email in emails}
        if not lowered:
            return {}
        return dict(
            self._active_memberships()
            .annotate(email_lower=Lower("user__email"))
            .filter(email_lower__in=lowered)
            .values_list("email_lower", "user_id")
        )
