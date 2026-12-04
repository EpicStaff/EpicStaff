"""Run admission: a deactivated organization starts no run, and runs again once reactivated.

The check runs before the session row is written (`tables/services/run_admission.py`), so the
refused request leaves the flow's session list unchanged. A user API key of a deactivated
organization is refused at authentication (401) before it gets that far, so the run is started
with a superadmin JWT: `POST /api/run-session/` takes the organization from the flow, not from
the request, and the refusal is the admission's 409 `organization_inactive`. The organization is
a fresh one, so the bootstrap organization the rest of the suite runs in is never deactivated.
Triggers only log their refusal, which a black-box test cannot see, so they are not covered.
"""

from collections.abc import Iterator

import pytest

from helpers.api import BASE_URL, ApiClient, assert_error
from helpers.bootstrap import unique_suffix
from helpers.flows import CreatedFlow, create_flow, run_flow_and_wait
from helpers.payloads import start_end_flow_save_payload
from helpers.redaction import Secret

RUN_TIMEOUT_SECONDS = 120


class FreshOrganization:
    """An organization with a Start -> End flow, and a superadmin client acting in it."""

    def __init__(self, superadmin_client: ApiClient, client: ApiClient, organization: dict, flow: CreatedFlow) -> None:
        self._superadmin_client = superadmin_client
        self.client = client
        self.id = organization["id"]
        self.flow = flow

    def deactivate(self) -> None:
        self._superadmin_client.post(f"/api/admin/organizations/{self.id}/deactivate/")

    def reactivate(self) -> None:
        self._superadmin_client.post(f"/api/admin/organizations/{self.id}/reactivate/")

    def session_count(self) -> int:
        """Sessions of the flow; readable only while the organization is active."""
        return self.client.get("/api/sessions/", params={"graph_id": self.flow.graph_id}).json()["count"]


@pytest.fixture
def fresh_organization(superadmin_client: ApiClient, superadmin_access_token: Secret) -> Iterator[FreshOrganization]:
    organization = superadmin_client.post(
        "/api/admin/organizations/", json={"name": f"e2e-admission-{unique_suffix()}"}, expect=201
    ).json()
    client = ApiClient.with_jwt(BASE_URL, superadmin_access_token, organization["id"])
    try:
        flow = create_flow(client, f"e2e-admission-flow-{unique_suffix()}", start_end_flow_save_payload)
        yield FreshOrganization(superadmin_client, client, organization, flow)
    finally:
        client.close()
        # Leave nothing deactivated behind, whatever the test did.
        superadmin_client.post(f"/api/admin/organizations/{organization['id']}/reactivate/", expect=None)


def test_deactivated_organization_refuses_the_run_and_writes_no_session(
    fresh_organization: FreshOrganization,
) -> None:
    assert fresh_organization.session_count() == 0
    fresh_organization.deactivate()

    response = fresh_organization.client.post(
        "/api/run-session/", json={"graph_id": fresh_organization.flow.graph_id, "variables": {}}, expect=None
    )

    assert_error(response, 409, "organization_inactive")
    fresh_organization.reactivate()
    assert fresh_organization.session_count() == 0


def test_reactivated_organization_runs_again(fresh_organization: FreshOrganization) -> None:
    fresh_organization.deactivate()
    refused = fresh_organization.client.post(
        "/api/run-session/", json={"graph_id": fresh_organization.flow.graph_id, "variables": {}}, expect=None
    )
    assert_error(refused, 409, "organization_inactive")

    fresh_organization.reactivate()
    run = run_flow_and_wait(
        fresh_organization.client, fresh_organization.flow.graph_id, {}, RUN_TIMEOUT_SECONDS
    )

    assert run.status == "end"
    assert fresh_organization.session_count() == 1
