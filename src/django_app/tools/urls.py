from rest_framework.routers import DefaultRouter

from tools.views.model_view_sets import (
    McpToolViewSet,
    PythonCodeToolConfigViewSet,
    PythonCodeToolViewSet,
)
from tools.views.tool_list_view_set import ToolListViewSet
from tools.views.tool_transfer_view_set import ToolTransferViewSet

router = DefaultRouter()
router.register(r"python-code-tool", PythonCodeToolViewSet)
router.register(r"mcp-tools", McpToolViewSet)
router.register(r"python-code-tool-configs", PythonCodeToolConfigViewSet)
router.register(r"tools", ToolTransferViewSet, basename="tools")
router.register(r"tool-list", ToolListViewSet, basename="tool-list")

urlpatterns = router.urls
