from collections.abc import Iterable

from django.db.models import CharField, Exists, OuterRef, Q, QuerySet, Value
from django.db.models.functions import Coalesce, Lower, NullIf, Trim
from rbac.models import OrganizationUser
from tables.models.user import User

CANDIDATES_LIMIT = 50


def member_display_name(user: User) -> str:
    """How a member approver is named to others: the display name, else the email.

    Deliberately not `User.effective_display_name`, which derives a name from the email.
    """
    return (user.display_name or "").strip() or user.email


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

        `name` is the display name, or the email when it is empty. Ordered by name, then
        email; `search` matches either, case-insensitive.
        """
        members = self._active_memberships().annotate(
            name=Coalesce(
                NullIf(Trim("user__display_name"), Value("")),
                "user__email",
                output_field=CharField(),
            )
        )
        if search:
            members = members.filter(Q(name__icontains=search) | Q(user__email__icontains=search))
        return list(
            members.order_by("name", "user__email").values("user_id", "name", "user__email")[:limit]
        )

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
