"""A market source on the internal network: a SuperAdmin marks it and gives its CA certificates
while the server allows it, a source keeps it when the server stops allowing it but syncs and
installs nothing, the access travels with the source to every fetch, and every change is logged.
"""

import ipaddress

import pytest
from plugins.models import MarketSource

from tests.plugins_tests.market_helpers import (  # noqa: F401
    MARKET_HOST,
    MARKET_URL,
    market,
    market_key,
    market_server,
    media_store,
    png_image,
    run_sync,
    sync_entries,
    sync_stream,
)
from cryptography.hazmat.primitives import hashes

from tests.plugins_tests.tls_certificates import CertificateAuthority

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("plugins_enabled")]

SOURCES_URL = "/api/admin/plugin-market-sources/"
PREVIEW_URL = f"{SOURCES_URL}preview/"
COMPANY_CA = CertificateAuthority("Company root CA")
OTHER_CA = CertificateAuthority("Company issuing CA")
COMPANY_CA_HASH = hashes.SHA256()
SWITCH_OFF_MESSAGE = (
    "Markets on the internal network are turned off on this server: the server administrator must set "
    "PLUGINS_MARKET_INTERNAL_NETWORKS_ENABLED (and PLUGINS_MARKET_INTERNAL_NETWORKS)."
)
CA_REFUSED_MESSAGE = (
    "CA certificates are allowed only for a source on the internal network: set internal_network to true."
)
INTERNAL_HOST = "market.internal.example"
# Django's own container network as these tests see it, whatever host runs them: a compose
# bridge, where `redis` is 172.18.0.5 and the Docker host's gateway 172.18.0.1.
OWN_NETWORKS = (ipaddress.ip_network("172.18.0.0/16"), ipaddress.ip_network("172.18.0.1/32"))


@pytest.fixture(autouse=True)
def own_container_networks(monkeypatch):
    monkeypatch.setattr("plugins.market.market_network_access.container_networks", lambda: OWN_NETWORKS)


@pytest.fixture
def switch_on(settings):
    settings.PLUGINS_MARKET_INTERNAL_NETWORKS_ENABLED = True
    settings.PLUGINS_MARKET_INTERNAL_NETWORKS = "192.168.110.80/32"
    return settings


@pytest.fixture
def switch_off(settings):
    settings.PLUGINS_MARKET_INTERNAL_NETWORKS_ENABLED = False
    return settings


def _add(client, key, **fields):
    return client.post(
        SOURCES_URL, {"url": MARKET_URL, "public_key": key.public_key.to_text(), **fields}, format="json"
    )


def _patch(client, source_id, body):
    return client.patch(f"{SOURCES_URL}{source_id}/", body, format="json")


@pytest.fixture
def source_id(superadmin_client, market_server, market_key):
    """A public source, added as every source was before this switch existed."""
    response = _add(superadmin_client, market_key)
    assert response.status_code == 201, response.content
    return response.json()["id"]


def _certificate_facts(ca):
    return {
        "subject": ca.certificate.subject.rfc4514_string(),
        "expires_at": ca.certificate.not_valid_after_utc.isoformat().replace("+00:00", "Z"),
    }


# ---- adding a source ----


def test_a_source_added_on_the_internal_network_keeps_its_ca_and_shows_only_their_facts(
    superadmin_client, switch_on, market_server, market_key, log_messages
):
    response = _add(
        superadmin_client, market_key, internal_network=True, internal_ca_certificates=COMPANY_CA.pem.decode()
    )

    assert response.status_code == 201, response.content
    body = response.json()
    assert body["internal_network"] is True
    [certificate] = body["internal_ca_certificates"]
    assert {key: certificate[key] for key in ("subject", "expires_at")} == _certificate_facts(COMPANY_CA)
    assert len(certificate["fingerprint_sha256"]) == 64
    assert "BEGIN CERTIFICATE" not in response.content.decode()
    source = MarketSource.objects.get(pk=body["id"])
    assert source.internal_ca_certificates == COMPANY_CA.pem.decode()
    # Every fetch of the addition was made with the access asked for.
    assert {(access.internal_network, access.ca_certificates) for access in market_server.accesses} == {
        (True, COMPANY_CA.pem.decode())
    }
    assert any(
        line.startswith("plugins.market.internal_network_changed actor=superadmin@example.com")
        and "internal_network=true was=false" in line
        for line in log_messages
    )
    assert f"plugins.market.internal_network_changed source={body['id']} url={MARKET_URL}" in log_messages
    assert f"plugins.market.internal_ca_changed source={body['id']} added={certificate['fingerprint_sha256']}" in log_messages


def test_a_source_added_without_the_flag_is_public_and_logs_no_internal_change(
    superadmin_client, market_server, market_key, log_messages
):
    body = _add(superadmin_client, market_key).json()

    assert (body["internal_network"], body["internal_ca_certificates"]) == (False, [])
    assert not any("internal_network_changed" in line for line in log_messages)
    assert {access.internal_network for access in market_server.accesses} == {False}


@pytest.mark.parametrize("route", ["preview", "add"])
def test_asking_for_the_internal_network_while_the_server_does_not_allow_it_is_refused(
    superadmin_client, switch_off, market_server, market_key, route
):
    if route == "preview":
        response = superadmin_client.post(PREVIEW_URL, {"url": MARKET_URL, "internal_network": True}, format="json")
    else:
        response = _add(superadmin_client, market_key, internal_network=True)

    assert response.status_code == 400
    assert response.json()["code"] == "market_internal_network_disabled"
    assert response.json()["message"] == SWITCH_OFF_MESSAGE
    assert market_server.requests == []
    assert MarketSource.objects.count() == 0


@pytest.mark.parametrize("route", ["preview", "add"])
def test_ca_certificates_without_the_internal_network_are_refused(
    superadmin_client, switch_on, market_server, market_key, route
):
    body = {"url": MARKET_URL, "internal_ca_certificates": COMPANY_CA.pem.decode()}
    if route == "preview":
        response = superadmin_client.post(PREVIEW_URL, body, format="json")
    else:
        response = _add(superadmin_client, market_key, internal_ca_certificates=COMPANY_CA.pem.decode())

    assert response.status_code == 400
    assert response.json() == {
        "status_code": 400,
        "code": "market_internal_ca_refused",
        "message": CA_REFUSED_MESSAGE,
        "errors": [{"loc": "internal_ca_certificates", "message": CA_REFUSED_MESSAGE}],
    }
    assert market_server.requests == []


# ---- changing a source ----


def test_marking_a_source_and_giving_its_ca_logs_each_change_and_queues_a_sync(
    superadmin_client, superadmin_user, switch_on, source_id, sync_stream, log_messages,
    django_capture_on_commit_callbacks,
):
    MarketSource.objects.filter(pk=source_id).update(sync_queued_at=None)

    with django_capture_on_commit_callbacks(execute=True):
        response = _patch(
            superadmin_client,
            source_id,
            {"internal_network": True, "internal_ca_certificates": COMPANY_CA.pem.decode() + OTHER_CA.pem.decode()},
        )

    assert response.status_code == 200, response.content
    body = response.json()
    assert body["internal_network"] is True
    assert [certificate["subject"] for certificate in body["internal_ca_certificates"]] == [
        "CN=Company root CA",
        "CN=Company issuing CA",
    ]
    assert body["sync"]["activity"] == "queued"
    assert sync_entries(sync_stream) == [{"source_id": str(source_id), "requested_by": str(superadmin_user.id)}]
    changes = [line for line in log_messages if line.startswith("plugins.market.internal_")]
    assert changes[0].startswith("plugins.market.internal_network_changed actor=superadmin@example.com (id ")
    assert changes[0].endswith(f"source={source_id} internal_network=true was=false")
    assert any("internal_ca_changed actor=" in line and "certificates=2 was=0" in line for line in changes)
    assert len([line for line in changes if " added=" in line]) == 2


def test_marking_a_source_while_the_server_does_not_allow_it_is_refused_and_changes_nothing(
    superadmin_client, switch_off, source_id, log_messages
):
    response = _patch(superadmin_client, source_id, {"internal_network": True})

    assert response.status_code == 400
    assert response.json() == {"status_code": 400, "code": "market_internal_network_disabled", "message": SWITCH_OFF_MESSAGE}
    assert MarketSource.objects.get(pk=source_id).internal_network is False
    assert not any("internal_network_changed" in line for line in log_messages)


def test_a_superadmin_can_always_take_the_access_away_and_the_ca_goes_with_it(
    superadmin_client, switch_off, source_id, log_messages
):
    MarketSource.objects.filter(pk=source_id).update(
        internal_network=True, internal_ca_certificates=COMPANY_CA.pem.decode()
    )

    response = _patch(superadmin_client, source_id, {"internal_network": False})

    assert response.status_code == 200
    assert (response.json()["internal_network"], response.json()["internal_ca_certificates"]) == (False, [])
    source = MarketSource.objects.get(pk=source_id)
    assert (source.internal_network, source.internal_ca_certificates) == (False, None)
    assert any("internal_network=false was=true" in line for line in log_messages)
    assert any("certificates=0 was=1" in line for line in log_messages)
    fingerprint = COMPANY_CA.certificate.fingerprint(COMPANY_CA_HASH).hex()
    assert f"plugins.market.internal_ca_changed source={source_id} removed={fingerprint}" in log_messages


def test_removing_the_ca_keeps_the_source_on_the_internal_network(superadmin_client, switch_on, source_id, log_messages):
    MarketSource.objects.filter(pk=source_id).update(
        internal_network=True, internal_ca_certificates=COMPANY_CA.pem.decode()
    )

    response = _patch(superadmin_client, source_id, {"internal_ca_certificates": None})

    assert (response.json()["internal_network"], response.json()["internal_ca_certificates"]) == (True, [])
    assert not any("internal_network_changed" in line for line in log_messages)
    assert any("certificates=0 was=1" in line for line in log_messages)


def test_the_same_values_again_change_and_log_nothing(superadmin_client, switch_on, source_id, log_messages):
    MarketSource.objects.filter(pk=source_id).update(internal_network=True)

    response = _patch(superadmin_client, source_id, {"internal_network": True})

    assert response.status_code == 200
    assert not any(line.startswith("plugins.market.internal_") for line in log_messages)


def test_ca_certificates_for_a_source_not_on_the_internal_network_are_refused(superadmin_client, switch_on, source_id):
    response = _patch(superadmin_client, source_id, {"internal_ca_certificates": COMPANY_CA.pem.decode()})

    assert response.status_code == 400
    assert response.json()["code"] == "market_internal_ca_refused"
    assert response.json()["errors"] == [{"loc": "internal_ca_certificates", "message": CA_REFUSED_MESSAGE}]
    assert MarketSource.objects.get(pk=source_id).internal_ca_certificates is None


@pytest.mark.parametrize(
    ("text", "message"),
    [
        (COMPANY_CA.issue(INTERNAL_HOST).pem.decode(), "is not a CA certificate (basicConstraints CA:TRUE)"),
        (CertificateAuthority("Old CA", expired=True).pem.decode(), "Certificate 1 (CN=Old CA) expired on "),
        (CertificateAuthority("Future CA", not_yet_valid=True).pem.decode(), "(CN=Future CA) is not valid until "),
        (COMPANY_CA.key_pem.decode(), "The text holds a private key."),
        (COMPANY_CA.pem.decode() * 11, "11 certificates were given; a source keeps at most 10."),
        ("A" * (64 * 1024 + 1), "The CA certificates are longer than 64 KiB."),
    ],
    ids=["not a CA", "expired", "not valid yet", "private key", "too many", "too big"],
)
def test_ca_certificates_are_checked_when_written(superadmin_client, switch_on, source_id, text, message):
    MarketSource.objects.filter(pk=source_id).update(internal_network=True)

    response = _patch(superadmin_client, source_id, {"internal_ca_certificates": text})

    assert response.status_code == 400
    body = response.json()
    assert body["code"] == "market_internal_ca_invalid"
    [error] = body["errors"]
    assert error["loc"] == "internal_ca_certificates"
    assert message in error["message"]
    assert body["message"] == error["message"]
    assert MarketSource.objects.get(pk=source_id).internal_ca_certificates is None


def test_an_empty_change_is_refused(superadmin_client, source_id):
    assert _patch(superadmin_client, source_id, {}).status_code == 400


def test_the_update_policy_still_changes_alone(superadmin_client, source_id):
    response = _patch(superadmin_client, source_id, {"update_policy": "automatic"})

    assert response.status_code == 200
    assert (response.json()["update_policy"], response.json()["internal_network"]) == ("automatic", False)


@pytest.mark.parametrize("method", ["get", "patch"])
def test_no_one_but_a_superadmin_reads_or_changes_it(client_as, admin_acme, acme, switch_on, source_id, method):
    client = client_as(admin_acme)
    client.credentials(HTTP_X_ORGANIZATION_ID=str(acme.id))

    response = getattr(client, method)(f"{SOURCES_URL}{source_id}/", {"internal_network": True}, format="json")

    assert response.status_code == 403
    assert MarketSource.objects.get(pk=source_id).internal_network is False


# ---- fetching for an internal-network source ----


def test_every_fetch_of_a_sync_and_of_its_images_carries_the_source_s_own_access(
    switch_on, source_id, market, market_server, media_store
):
    market.publish("weather", "0.1.0")
    market.set_listing("weather", icon=png_image("weather icon"))
    MarketSource.objects.filter(pk=source_id).update(
        internal_network=True, internal_ca_certificates=COMPANY_CA.pem.decode()
    )
    market_server.accesses.clear()

    run_sync(source_id)

    assert MarketSource.objects.get(pk=source_id).sync_status == "ok"
    # One fetcher for the market's files, one for the images: the icon was downloaded.
    assert len(market_server.accesses) == 2
    assert market.image_reference("weather", "icon")["path"] in market_server.requested_names
    assert {(access.internal_network, access.ca_certificates) for access in market_server.accesses} == {
        (True, COMPANY_CA.pem.decode())
    }


def test_a_preview_on_the_internal_network_is_fetched_with_that_access_and_logged(
    superadmin_client, switch_on, market_server, log_messages
):
    response = superadmin_client.post(
        PREVIEW_URL,
        {"url": MARKET_URL, "internal_network": True, "internal_ca_certificates": COMPANY_CA.pem.decode()},
        format="json",
    )

    assert response.status_code == 200, response.content
    assert [(access.internal_network, access.ca_certificates) for access in market_server.accesses] == [
        (True, COMPANY_CA.pem.decode())
    ]
    assert any(
        line.startswith("plugins.market.source_previewed actor=")
        and line.endswith("internal_network=true ca_certificates=1")
        for line in log_messages
    )


def test_when_the_server_stops_allowing_it_the_source_is_kept_and_its_sync_says_why(
    switch_off, source_id, market_server
):
    MarketSource.objects.filter(pk=source_id).update(internal_network=True)
    requests_before = len(market_server.requests)

    run_sync(source_id)

    source = MarketSource.objects.get(pk=source_id)
    assert (source.sync_status, source.sync_error_code) == ("failing", "market_internal_network_disabled")
    assert source.sync_error_message == SWITCH_OFF_MESSAGE
    assert len(market_server.requests) == requests_before


def test_the_background_sync_reaches_an_internal_network_source_at_its_internal_address(
    switch_on, settings, market_host_network
):
    settings.PLUGINS_DEV_MODE = False
    source = MarketSource.objects.create(
        base_url="https://market.internal.example:8443/", name="Company market",
        market_document={}, internal_network=True,
    )
    market_host_network.answer("market.internal.example", "192.168.110.80")

    run_sync(source.pk)

    # The test network refuses the connection it recorded: the address check let it through.
    assert market_host_network.connections == [("192.168.110.80", 8443)]
    assert "not a public internet address" not in MarketSource.objects.get(pk=source.pk).sync_error_message


def test_the_background_sync_refuses_an_unmarked_source_on_an_internal_address_and_says_what_helps(
    switch_on, settings, market_host_network
):
    settings.PLUGINS_DEV_MODE = False
    source = MarketSource.objects.create(
        base_url="https://market.internal.example/", name="Company market", market_document={}
    )
    market_host_network.answer("market.internal.example", "100.64.1.2")

    run_sync(source.pk)

    source.refresh_from_db()
    assert source.sync_error_code == "market_unreachable"
    assert source.sync_error_message.endswith(
        "market.internal.example resolves to 100.64.1.2, which is not a public internet address. If this market is on "
        "your internal network, mark the source as such."
    )
    assert market_host_network.connections == []


def test_the_background_sync_refuses_an_internal_network_source_outside_the_server_s_networks(
    switch_on, settings, market_host_network
):
    settings.PLUGINS_DEV_MODE = False
    settings.PLUGINS_MARKET_INTERNAL_NETWORKS = "10.0.0.0/8"
    source = MarketSource.objects.create(
        base_url="https://market.internal.example/", name="Company market", market_document={}, internal_network=True
    )
    market_host_network.answer("market.internal.example", "192.168.110.80")

    run_sync(source.pk)

    assert "outside the networks PLUGINS_MARKET_INTERNAL_NETWORKS allows" in MarketSource.objects.get(
        pk=source.pk
    ).sync_error_message
    assert market_host_network.connections == []



@pytest.mark.parametrize(
    ("host", "address"),
    [("redis", "172.18.0.5"), ("market.internal.example", "172.18.0.2"), ("market.internal.example", "172.18.0.1")],
    ids=["a service name", "the container's own address", "the gateway"],
)
def test_no_internal_network_source_reaches_django_s_own_container_network_even_inside_the_list(
    switch_on, settings, market_host_network, host, address
):
    settings.PLUGINS_DEV_MODE = False
    settings.PLUGINS_MARKET_INTERNAL_NETWORKS = "172.16.0.0/12"
    source = MarketSource.objects.create(
        base_url=f"https://{host}/", name="Company market", market_document={}, internal_network=True
    )
    market_host_network.answer(host, address)

    run_sync(source.pk)

    message = MarketSource.objects.get(pk=source.pk).sync_error_message
    assert message.endswith(
        f"{host} resolves to an address on EpicStaff's own network, which EpicStaff never connects to for a market."
    )
    assert "172.18" not in message
    assert market_host_network.connections == []
