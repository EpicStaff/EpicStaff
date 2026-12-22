"""org_visible_queryset / OrgVisiblePrimaryKeyRelatedField must scope every org-owned
model by its owning-org FK, found by convention (named `org` on every org-owned model,
`tables` and `agents` alike), and must refuse a model without one instead of returning
it unfiltered."""

from types import SimpleNamespace

import pytest
from django.apps import apps
from django.core.exceptions import ImproperlyConfigured
from rest_framework import serializers

from agents.models import AgentDefinition, Surface
from rbac.models import Organization
from rbac.scoping.fields import (
    OrgScopedPrimaryKeyRelatedField,
    OrgVisiblePrimaryKeyRelatedField,
    org_visible_queryset,
)
from tables.models import Label, PythonCode
from ai_models.models import LLMModel, Provider
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403
from tools.models import PythonCodeTool


OWNING_ORG_FK_NAME = "org"


def test_every_fk_to_organization_follows_naming_convention():
    misnamed = [
        f"{model._meta.label}.{field.name}"
        for model in apps.get_models()
        for field in model._meta.get_fields()
        if field.concrete
        and (field.many_to_one or field.one_to_one)
        and field.related_model is Organization
        and field.name != OWNING_ORG_FK_NAME
    ]

    assert misnamed == []


def _request_in(org):
    """A request whose active org is already resolved, as OrgContextService caches it."""
    return SimpleNamespace(_rbac_active_org_id=org.id)


def _visible_ids(model, org):
    return set(org_visible_queryset(model, org.id).values_list("id", flat=True))


def _python_code_tool(name, org, built_in):
    return PythonCodeTool.objects.create(
        name=name,
        description="d",
        python_code=PythonCode.objects.create(code="def main(): pass"),
        built_in=built_in,
        org=org,
    )


@pytest.mark.django_db
@pytest.mark.parametrize(
    "make",
    [
        lambda org, name: AgentDefinition.objects.create(
            org=org, name=name, instruction_list=[{"name": "Instruction_1.md", "content": "x"}]
        ),
        lambda org, name: Surface.objects.create(org=org, name=name),
        lambda org, name: Label.objects.create(name=name, org=org),
    ],
    ids=["agent-definition", "surface", "label"],
)
def test_strict_org_model_shows_own_org_only(acme, beta, make):
    own = make(acme, "xorg-acme")
    foreign = make(beta, "xorg-beta")

    visible_ids = _visible_ids(type(own), acme)

    assert own.id in visible_ids
    assert foreign.id not in visible_ids


@pytest.mark.django_db
@pytest.mark.parametrize(
    "make",
    [
        lambda name, org, built_in: LLMModel.objects.create(
            name=name, is_custom=not built_in, org=org
        ),
        _python_code_tool,
    ],
    ids=["is-custom-hybrid", "built-in-hybrid"],
)
def test_hybrid_model_shows_built_ins_and_own_org_only(acme, beta, make):
    built_in = make("xorg-built-in", None, True)
    own = make("xorg-acme", acme, False)
    foreign = make("xorg-beta", beta, False)

    visible_ids = _visible_ids(type(own), acme)

    assert {built_in.id, own.id} <= visible_ids
    assert foreign.id not in visible_ids


@pytest.mark.django_db
@pytest.mark.parametrize(
    "field_class", [OrgVisiblePrimaryKeyRelatedField, OrgScopedPrimaryKeyRelatedField]
)
def test_related_field_rejects_other_org_pk_as_nonexistent(acme, beta, field_class):
    foreign = Surface.objects.create(org=beta, name="beta-surface")

    class SurfaceRefSerializer(serializers.Serializer):
        surface = field_class(queryset=Surface.objects.all())

    serializer = SurfaceRefSerializer(
        data={"surface": foreign.id}, context={"request": _request_in(acme)}
    )

    assert not serializer.is_valid()
    assert serializer.errors["surface"][0].code == "does_not_exist"


@pytest.mark.django_db
class TestModelWithoutOwningOrgFailsClosed:
    def test_org_visible_queryset_raises(self, acme):
        with pytest.raises(ImproperlyConfigured):
            org_visible_queryset(Provider, acme.id)

    def test_related_field_raises(self, acme):
        provider = Provider.objects.create(name="xorg-provider")

        class ProviderRefSerializer(serializers.Serializer):
            provider = OrgVisiblePrimaryKeyRelatedField(queryset=Provider.objects.all())

        serializer = ProviderRefSerializer(
            data={"provider": provider.id}, context={"request": _request_in(acme)}
        )

        with pytest.raises(ImproperlyConfigured):
            serializer.is_valid()
