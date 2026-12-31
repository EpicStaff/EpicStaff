from typing import ClassVar

from django.conf import settings
from django.db import models
from rbac.models import LastEditTrackedModel
from tables.models.base_models import (
    ActiveManager,
    DeletedManager,
    SoftDeleteMixin,
    soft_delete_consistency_constraint,
)

from proxies.models import AbstractBinding


class SandboxVenvBinding(AbstractBinding, LastEditTrackedModel, SoftDeleteMixin):
    """Which organization may reach one of the sandbox's venvs. A recycle-bin root.

    The venv stays in the sandbox while its binding is in the bin, so Python code of
    binned tools and nodes keeps its link (soft_delete_keeps_references) and a restore
    reconnects nothing.
    """

    soft_delete_keeps_references: ClassVar[bool] = True

    objects = ActiveManager()
    deleted_objects = DeletedManager()
    all_objects = models.Manager()

    # Favoriting is personal, so the mark belongs to a user and a venv together, not to
    # the binding alone: one organization's members each have their own.
    favorited_by = models.ManyToManyField(
        settings.AUTH_USER_MODEL,
        related_name="favorited_venvs",
        blank=True,
    )
    # The venv that custom tools and Python nodes of the organization run in when their
    # code names none. A setting of the organization: the sandbox never learns of it.
    is_default = models.BooleanField(default=False)

    class Meta(AbstractBinding.Meta):
        abstract = False
        default_manager_name = "objects"
        base_manager_name = "all_objects"
        constraints = [
            soft_delete_consistency_constraint(),
            models.UniqueConstraint(
                fields=["org"],
                condition=models.Q(is_default=True, active=True),
                name="proxies_one_default_venv_per_org",
            ),
        ]


class SandboxCustomLibraryBinding(AbstractBinding):
    """Which organization may reach one of the sandbox's custom libraries.

    The library's wheels have no binding of their own: the sandbox addresses a
    wheel only under its library and checks the pair, so a wheel is reachable
    exactly where the library is, and this binding is what scopes both.
    """

    # Personal, like a venv favorite: each member of the organization has their own.
    favorited_by = models.ManyToManyField(
        settings.AUTH_USER_MODEL,
        related_name="favorited_custom_libraries",
        blank=True,
    )
