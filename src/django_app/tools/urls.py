from rest_framework.routers import DefaultRouter

from tools.views.model_view_sets import (
    McpToolViewSet,
    PythonCodeToolConfigViewSet,
    PythonCodeToolViewSet,
    ToolFilterPresetViewSet,
)

router = DefaultRouter()
router.register(r"python-code-tool", PythonCodeToolViewSet)
router.register(r"mcp-tools", McpToolViewSet)
router.register(r"python-code-tool-configs", PythonCodeToolConfigViewSet)
router.register(r"tool-filter-presets", ToolFilterPresetViewSet)

urlpatterns = router.urls
