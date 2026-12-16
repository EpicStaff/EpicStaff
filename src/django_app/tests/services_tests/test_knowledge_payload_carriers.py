"""The knowledge payloads carry credentials by the <field>_secret_id convention.

A carrier field must be excluded from every dump, so no Secret id reaches a
Redis payload or anything persisted from it, and every carrier must have its paired
plaintext slot or SecretResolver raises.
"""

import pytest

from src.shared.models.agents import AgentData, RealtimeAgentChatData
from src.shared.models.knowledge import ProcessRagIndexingMessage

CARRIERS = [
    (ProcessRagIndexingMessage, "embedder_api_key_secret_id", "embedder_api_key"),
    (ProcessRagIndexingMessage, "llm_api_key_secret_id", "llm_api_key"),
    (AgentData, "rag_embedder_api_key_secret_id", "rag_embedder_api_key"),
    (RealtimeAgentChatData, "rag_embedder_api_key_secret_id", "rag_embedder_api_key"),
    (RealtimeAgentChatData, "rag_llm_api_key_secret_id", "rag_llm_api_key"),
]


@pytest.mark.parametrize(("model", "carrier", "plaintext"), CARRIERS)
def test_every_carrier_is_excluded_from_dumps_and_has_its_plaintext_slot(
    model, carrier, plaintext
):
    assert model.model_fields[carrier].exclude is True
    assert plaintext in model.model_fields


def test_carrier_id_never_appears_in_a_dump():
    message = ProcessRagIndexingMessage(
        rag_id=1,
        rag_type="graph",
        collection_id=2,
        embedder_api_key_secret_id=7,
        llm_api_key_secret_id=8,
    )
    dumped = message.model_dump()
    assert "embedder_api_key_secret_id" not in dumped
    assert "llm_api_key_secret_id" not in dumped
    assert dumped["embedder_api_key"] is None
