"""`fix_sequences`, run at every start: a sequence catches up with its table, never goes back."""

import pytest
from ai_models.models import LLMModel
from django.core.management import call_command

pytestmark = [pytest.mark.django_db]


def _llm_model(organization, name, **fields):
    return LLMModel.objects.create(org=organization, name=name, **fields)


def test_a_row_inserted_with_an_id_past_the_sequence_is_never_collided_with(default_org):
    ahead = _llm_model(default_org, "restored", id=_llm_model(default_org, "probe").pk + 1000)

    call_command("fix_sequences")

    assert _llm_model(default_org, "next").pk > ahead.pk


def test_the_id_of_a_deleted_row_is_never_handed_out_again(default_org):
    call_command("fix_sequences")
    deleted = _llm_model(default_org, "deleted")
    deleted_id = deleted.pk
    deleted.delete()

    call_command("fix_sequences")

    assert _llm_model(default_org, "new").pk > deleted_id

