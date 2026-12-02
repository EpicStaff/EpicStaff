from __future__ import annotations

from django.db import transaction

from agents.models.surface_models import InlineSurface
from agents.services.surface_content_service import (
    INLINE_SURFACE_CONTENT,
    SurfaceContentService,
)
from agents.validators.surface_validator import SurfaceValidator


class InlineSurfaceService:
    """Owns create / update / delete of a TaskNode's InlineSurface.

    `data=None` deletes the inline surface (and its content, via CASCADE).
    A dict upserts the scalar fields and syncs every content list (see SurfaceContentService).
    """

    @staticmethod
    @transaction.atomic
    def apply(*, task_node, data):
        if data is None:
            InlineSurface.objects.filter(task_node=task_node).delete()
            return None

        inline, _ = InlineSurface.objects.update_or_create(
            task_node=task_node,
            defaults={
                "instructions": data.get("instructions", ""),
            },
        )

        SurfaceContentService.sync_python_tools(
            inline, data.get("python_tools", []), INLINE_SURFACE_CONTENT
        )
        SurfaceContentService.sync_mcp_tools(
            inline, data.get("mcp_tools", []), INLINE_SURFACE_CONTENT
        )
        SurfaceValidator.validate_storage_items_org(
            data.get("storage_items", []), task_node.graph.org_id
        )
        SurfaceContentService.sync_storage_items(
            inline, data.get("storage_items", []), INLINE_SURFACE_CONTENT
        )
        SurfaceContentService.sync_knowledge(
            inline, data.get("knowledge", []), INLINE_SURFACE_CONTENT
        )

        return inline
