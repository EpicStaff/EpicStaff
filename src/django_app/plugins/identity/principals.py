"""`request.user` of a request a plugin's backend makes with its service-account key."""

from django.conf import settings
from rbac.access.effective import EffectivePermissions
from rbac.exceptions import OrgMembershipRequiredError
from tables.models import Secret

from plugins.access.declared_access import package_declared_access_bits
from plugins.access.people_service import PluginPeopleService
from plugins.configuration.limits import plugin_limits
from plugins.exceptions import OnBehalfOfNotAllowedError
from plugins.models import PluginGrant, PluginPackage, PluginServiceAccount


class PluginServiceAccountPrincipal:
    """A plugin's service account in the one organization its grant is to.

    Implements `rbac.access.principals.PinnedOrgPrincipal`: rbac resolves its permissions in
    `pinned_org_id` to the plugin's declared access, and treats every other organization as
    one it is not a member of. It is not a `User` and deliberately has no `id`, `pk`, `email`,
    `username` or `is_active`, so code that would store it as a person, an author or an
    editor fails instead of picking a wrong user. The person a call is made for, when the
    plugin names one and may, is `person`.
    """

    is_authenticated = True
    is_anonymous = False
    is_superadmin = False
    is_plugin_credential = True

    def __init__(
        self,
        *,
        service_account_id: int,
        grant_id: int,
        pinned_org_id: int,
        plugin_identifier: str,
        plugin_name: str,
        package: PluginPackage,
        requests_per_minute: int,
        development_key: bool,
        person=None,
    ):
        self.service_account_id = service_account_id
        self.grant_id = grant_id
        self.pinned_org_id = pinned_org_id
        self.plugin_identifier = plugin_identifier
        self.display_name = f"{plugin_name} (plugin)"
        self.rate_limit_key = f"plugin-service-account:{service_account_id}"
        self.requests_per_minute = requests_per_minute
        # Authenticated with a development key, through the development API listener.
        self.development_key = development_key
        self.person = person
        self._package = package
        # Secret ids already confirmed as the plugin's own and still existing. The principal
        # lives for one request, so a bulk save of many rows that reference the same secrets
        # asks the database about each id once.
        self._confirmed_own_secret_ids: set[int] = set()

    def resolve_effective_permissions(self, org_id: int) -> EffectivePermissions:
        """The plugin's declared access in the pinned organization; no rights anywhere else.

        Raises:
            OrgMembershipRequiredError: `org_id` is not the pinned organization.
        """
        if org_id != self.pinned_org_id:
            raise OrgMembershipRequiredError()
        return EffectivePermissions(
            is_superadmin=False,
            role=None,
            by_resource=package_declared_access_bits.get(self._package),
        )

    def may_reference_secrets(self, secret_ids: frozenset[int]) -> bool:
        """Only secrets the plugin created under this grant, and that still exist.

        Never the organization's other secrets, whatever access the plugin declares and
        whoever the call is made for: the plugin chooses where a referencing row sends the
        value, so referencing a secret it did not create would hand it the value.
        """
        # Imported here: the ownership modules import this one.
        from plugins.ownership.existing_owned import owned_existing_ids

        unconfirmed = secret_ids - self._confirmed_own_secret_ids
        if not unconfirmed:
            return True
        found = owned_existing_ids(self.grant_id, Secret, unconfirmed)
        self._confirmed_own_secret_ids |= found
        return unconfirmed <= found

    def __str__(self) -> str:
        return f"plugin {self.plugin_identifier} (org {self.pinned_org_id})"


def service_account_principal_for(
    grant: PluginGrant, *, person=None, development_key: bool = False
) -> PluginServiceAccountPrincipal:
    """Build the principal the grant's service account calls EpicStaff with.

    The one place that builds it, so a call authenticated with a key and a run started for
    the plugin without one (a subflow its session dispatches) see the same plugin. Checks
    nothing: the caller has established that the account may call.

    Args:
        grant: Comes with its service account, plugin and current package loaded.
        person: The person the call is made for, already checked; None when the plugin acts
            on its own.
    """
    plugin = grant.plugin
    package = plugin.current_package
    return PluginServiceAccountPrincipal(
        service_account_id=grant.service_account.pk,
        grant_id=grant.pk,
        pinned_org_id=grant.org_id,
        plugin_identifier=plugin.identifier,
        plugin_name=plugin.name,
        package=package,
        development_key=development_key,
        requests_per_minute=plugin_limits(plugin, package.parsed_manifest).effective[
            "requests_per_minute"
        ],
        person=person,
    )


def service_account_principal_if_callable(
    plugin_identifier: str, org_id: int, *, person_id: int | None = None
) -> PluginServiceAccountPrincipal | None:
    """The principal the plugin's service account would call with in the organization now.

    For work a plugin started earlier that starts more work later, without a request of the
    plugin's: the plugin must still be able to call EpicStaff there, and to act for the
    person, as a key with `X-EpicStaff-On-Behalf-Of` would need to
    (`PluginServiceAccountAuthentication`). One query, two with a person.

    Args:
        person_id: The person the earlier work was started for, or None.

    Returns:
        None when the plugin could not call: the platform is off, the plugin has no grant
        to the organization whose service account holds keys, its current package has no
        backend, or it may no longer act for the person.
    """
    if not settings.PLUGINS_ENABLED:
        return None
    grant = (
        PluginGrant.objects.with_current_package()
        .select_related("service_account")
        .filter(
            plugin__identifier=plugin_identifier,
            org_id=org_id,
            service_account__in=PluginServiceAccount.objects.key_holding(),
        )
        .first()
    )
    if grant is None or grant.plugin.current_package.parsed_manifest.backend is None:
        return None
    person = None
    if person_id is not None:
        try:
            person = PluginPeopleService().on_behalf_of(grant, person_id)
        except OnBehalfOfNotAllowedError:
            return None
    return service_account_principal_for(grant, person=person)
