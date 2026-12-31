from tables.models.graph_models import Graph
from tables.services.graph_content_write_service import GraphContentWriteService


class GraphContentWriteViewSetMixin:
    """Raises the flow's `save_version` with every create, update and delete of its content.

    For the viewsets of nodes, edges, notes and agent tasks. Without it a flow opened
    before the write would overwrite it on its next save, unnoticed.

    Place it FIRST in the base list: `OrgScopedChildViewSetMixin.perform_create` saves
    without calling `super()`, and the checks of the mixins between them must run inside
    its transaction, on the reloaded row. The parent-in-active-org check runs before
    anything is locked, so another org's flow is a 404 and is never touched; the child
    mixin runs the same check again afterwards, and it is idempotent.

    A viewset whose `create` / `update` bypass `perform_create` / `perform_update` wraps
    its write in `GraphContentWriteService.write` itself.
    """

    def perform_create(self, serializer):
        self._assert_parent_in_active_org(serializer)
        target_graph = self.get_target_graph(serializer.validated_data)
        with GraphContentWriteService().write(self.request.user, target_graph=target_graph):
            super().perform_create(serializer)

    def perform_update(self, serializer):
        self._assert_parent_in_active_org(serializer)
        with GraphContentWriteService().write(
            self.request.user,
            instance=serializer.instance,
            target_graph=self.get_target_graph(serializer.validated_data),
        ):
            super().perform_update(serializer)

    def perform_destroy(self, instance):
        with GraphContentWriteService().write(self.request.user, instance=instance):
            super().perform_destroy(instance)

    def get_target_graph(self, validated_data: dict) -> Graph | None:
        """Return the flow `validated_data` puts the row in, or None when it names none."""
        return validated_data.get("graph")
