"""The limits on members' requests to add a plugin, and who a request goes to.

Fixed rather than settings, as `PluginTokenIpThrottle`'s are: they protect an organization's
admins from being flooded, and no deployment has a reason to loosen them.

- One request per member and plugin every `REQUEST_COOLDOWN`: an admin who ignores a request is
  not asked again by the same person for a week, and a member who sees nothing happen can still
  ask again within a normal decision cycle.
- At most `MAX_REQUESTS_PER_DAY` requests per member and organization in any 24 hours, across
  plugins: one account cannot walk the catalogue to flood the admins.
- The admins are emailed at most once per organization and plugin every `ADMIN_EMAIL_WINDOW`:
  fifty members asking for the same plugin must not mean fifty emails per admin.
"""

from datetime import timedelta

from rbac.access.permission_holders import active_members_holding

from plugins.access.plugin_management import MANAGE_PLUGINS_PERMISSION, MANAGE_PLUGINS_RESOURCE
from plugins.market.market_alerts import EmailRecipient

REQUEST_COOLDOWN = timedelta(days=7)
MAX_REQUESTS_PER_DAY = 10
REQUESTS_PER_DAY_WINDOW = timedelta(hours=24)
ADMIN_EMAIL_WINDOW = timedelta(hours=24)


def request_recipients(org_id: int) -> list[EmailRecipient]:
    """Who a request in organization `org_id` is emailed to: its active members holding the bit
    that manages plugins (`plugin_management`), who can act on it, with an address; by id. The requester is never one
    of them: whoever holds the bit is refused a request (`plugin_request_not_needed`).

    No fallback to the SuperAdmins: they are not the organization's admins.
    """
    return [
        EmailRecipient(user_id, email)
        for user_id, email in active_members_holding(
            org_id, MANAGE_PLUGINS_RESOURCE, MANAGE_PLUGINS_PERMISSION
        )
        .exclude(email="")
        .values_list("pk", "email")
    ]
