from django.db import models
from rbac.models import OrgScopedModel

from plugins.models.market import MarketSource

REQUEST_PER_REQUESTER_CONSTRAINT = "plugins_request_org_requester_plugin_uniq"


class PluginRequest(OrgScopedModel):
    """A member's request that their organization's admins add a plugin, and when the admins
    were told about it.

    One row per requester and plugin in an organization (`created_by` is the requester),
    updated by each new request. `org` is NOT NULL in the database. The plugin is named by
    identifier, not by a foreign key, so the row outlives the plugin. `source` is the Store
    listing it was asked from, for the email's link; null once that source is removed.
    `notified_at` is when this request claimed the organization's email window for the plugin:
    set with the row, before the email goes out, so a second request meanwhile sends none, and
    put back when no email could be delivered. Null when the admins had already been told
    about the plugin within the window, so this request sent no email.

    Written so that a notification center can take the rows over: it reads them and supplies
    its own notifier (`plugin_requests.plugin_request_notifier.PluginRequestNotifier`).
    """

    plugin_identifier = models.CharField(max_length=32)
    source = models.ForeignKey(
        MarketSource, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    requested_at = models.DateTimeField()
    notified_at = models.DateTimeField(null=True, blank=True)

    class Meta(OrgScopedModel.Meta):
        constraints = [
            models.UniqueConstraint(
                fields=["org", "created_by", "plugin_identifier"],
                name=REQUEST_PER_REQUESTER_CONSTRAINT,
            ),
        ]
        indexes = [
            *OrgScopedModel.Meta.indexes,
            # The email window asks when the organization's admins were last told about a plugin.
            models.Index(
                fields=["org", "plugin_identifier", "notified_at"],
                name="plugins_request_by_org_plugin",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.plugin_identifier} requested in org {self.org_id} by {self.created_by_id}"
