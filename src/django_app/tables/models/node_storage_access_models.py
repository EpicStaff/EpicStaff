from agents.models.surface_models import BaseSurfaceStorageItem
from django.db import models


class NodeStorageAccessList(models.Model):
    """The files and folders one machine of a flow node may reach, and how.

    Owned by exactly one node field (a OneToOne from the node); a node without a list
    reaches no files. The list goes when its node is hard-deleted
    (tables.signals.node_storage_access_signals); binning the node keeps it.
    """


class NodeStorageAccessItem(BaseSurfaceStorageItem):
    """One file or folder of a node's access list, with its list/view/edit/delete flags.

    Binning the file hard-deletes the row (the inherited soft_delete_reference_fields and
    db_sync.storage_file_link_models), so a restored file comes back without it.
    """

    access_list = models.ForeignKey(
        NodeStorageAccessList,
        on_delete=models.CASCADE,
        related_name="storage_items",
        help_text="Access list this entry belongs to.",
    )
    storage_file = models.ForeignKey(
        "tables.StorageFile",
        on_delete=models.CASCADE,
        related_name="+",
        help_text="StorageFile whose access is being configured for the node.",
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["access_list", "storage_file"],
                name="uniq_node_storage_access_item",
            ),
        ]
