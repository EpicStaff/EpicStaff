"""The recycle-bin actions of flow versions.

They live on a viewset of their own because `graph-versions/<pk>/restore/` already
rolls a flow back to a version. Versions are read, renamed and deleted through
GraphVersionViewSet.
"""

from rbac.access.gates import HasOrgPermission
from rbac.models.enums import ResourceType
from rbac.scoping.mixins import OrgScopedViewSetMixin
from rest_framework import viewsets
from rest_framework.permissions import IsAuthenticated
from tables.models import GraphVersion
from tables.services.recycle_bin.sources import RecycleBinSource
from tables.views.recycle_bin_mixins import RECYCLE_BIN_ACTION_MAP, RecycleBinActionsMixin


class FlowVersionRecycleBinViewSet(
    OrgScopedViewSetMixin, RecycleBinActionsMixin, viewsets.GenericViewSet
):
    # Names the served model for user-action records (`model_of`); never queried; every
    # bin action reads through RecycleBinService.binned, scoped to the version's own org.
    queryset = GraphVersion.objects.none()
    permission_classes = [IsAuthenticated, HasOrgPermission]
    rbac_resource_type = ResourceType.FLOWS
    rbac_action_map = {**RECYCLE_BIN_ACTION_MAP}
    recycle_bin_resource_key = RecycleBinSource.FLOW_VERSION
