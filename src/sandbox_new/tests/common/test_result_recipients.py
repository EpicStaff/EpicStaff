"""The sandbox's recipients and the producers' are two copies of one list."""

from src.shared.models.sandbox_execution import CodeResultRecipient

from common.result_recipients import ResultRecipient


def test_the_sandbox_knows_exactly_the_services_the_producers_can_name():
    """A service only the producers know would have every one of its submissions refused."""
    assert {recipient.value for recipient in ResultRecipient} == {
        recipient.value for recipient in CodeResultRecipient
    }
