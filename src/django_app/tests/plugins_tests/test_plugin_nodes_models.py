"""The documents django_app and a plugin node exchange about a plugin's database and outbound hosts."""

import json

import pytest
from epicstaff_plugin.contracts.manifest import MAX_OUTBOUND_HOSTS
from pydantic import ValidationError

from src.shared.models.plugin_nodes import (
    MAX_APPLIED_MIGRATIONS,
    MAX_LAST_ERROR_LENGTH,
    DatabaseNames,
    DatabaseReport,
    DesiredPlacement,
    DesiredRemoval,
    DesiredState,
    HookResult,
    NodeReport,
    RuntimeCredentials,
    RuntimeDatabaseCredentials,
    database_names_for,
    is_reportable_migration_name,
)

APP_PASSWORD = "Xk3_-9qZtR7vLm2NpQs8WcYe4HjBfAu6DgKoIn1E5rT"
INSTALLATION_ID = "0f8c2d4e6a1b3c5d7e9f0a2b4c6d8e0f"
NAME_FIELDS = ("database_name", "owner_role", "app_role", "job_role")
NOT_PACKAGE_MIGRATIONS = (
    "1_places.sql",
    "0001_places.sql",
    "001_Places.sql",
    "001_places.SQL",
    "001_.sql",
    "001-places.sql",
    "../001_places.sql",
    "001_places.sql.bak",
)


def _database(identifier="weather", **changes):
    names = database_names_for(identifier)
    return {
        "server": {"name": "plugins_db", "host": "plugins_db", "port": 5432},
        "installation_id": INSTALLATION_ID,
        "database_name": names.database,
        "owner_role": names.owner_role,
        "app_role": names.app_role,
        "job_role": names.job_role,
        "connection_limit": 3,
        "statement_timeout_seconds": 10,
        **changes,
    }


def _placement(identifier="weather", **changes):
    return {
        "placement_id": 1,
        "plugin_identifier": identifier,
        "desired_state": "running",
        "restart_generation": 0,
        "package": {
            "package_id": 1,
            "version": "0.5.0",
            "sha256": "a" * 64,
            "size": 1024,
            "trust": "untrusted",
            "signer_public_key": None,
        },
        "runtime": {
            "python": "3.12",
            "entrypoint": "plugin.app:app",
            "port": 20001,
            "unix_uid": 20000,
            "memory_mb": 256,
            "cpu_priority": "normal",
        },
        "credentials_revision": "b" * 64,
        "settings_revision": 0,
        **changes,
    }


def _desired_state(*placements, removals=None):
    state = {
        "format": 1,
        "node": {"name": "node-1"},
        "revision": "c" * 64,
        "generated_at": "2026-10-21T10:00:00Z",
        "placements": list(placements),
    }
    if removals is not None:
        state["removals"] = list(removals)
    return state


def _removal(identifier="weather", **changes):
    return {
        "placement_id": 2,
        "plugin_identifier": identifier,
        "unix_uid": 20001,
        "port": 20002,
        "generation": 0,
        **changes,
    }


def _credentials(**changes):
    return {
        "placement_id": 1,
        "credentials_revision": "b" * 64,
        "settings_revision": 0,
        "runtime_file": {
            "format": 1,
            "plugin": {"identifier": "weather", "version": "0.5.0"},
            "issuer": "https://epicstaff.example.com",
            "public_url": "https://weather.plugins.example.com",
            "epicstaff_public_url": "https://epicstaff.example.com",
            "epicstaff_api_url": "http://django_app:8000/api/",
            "settings": {},
            "secret_settings": {},
            "service_accounts": {},
            "jwks": {
                "keys": [
                    {
                        "kty": "OKP",
                        "crv": "Ed25519",
                        "x": "1" * 43,
                        "kid": "0123456789abcdef",
                        "alg": "EdDSA",
                        "use": "sig",
                    }
                ]
            },
            "public_paths": [],
        },
        **changes,
    }


def _placement_report(**changes):
    return {
        "placement_id": 1,
        "observed_state": "running",
        "health": "ok",
        "restarts": 0,
        **changes,
    }


def _node_report(*placements, removals=None):
    report = {
        "format": 1,
        "agent_version": "1.0.0",
        "reported_at": "2026-10-21T10:00:00Z",
        "placements": list(placements),
    }
    if removals is not None:
        report["removals"] = list(removals)
    return report


def _database_report(**changes):
    return {
        "installation_id": INSTALLATION_ID,
        "state": "ready",
        "applied_migrations": ["001_places.sql"],
        **changes,
    }


def test_a_dash_in_the_identifier_becomes_an_underscore_in_every_name():
    assert database_names_for("my-plugin") == DatabaseNames(
        database="plugin_my_plugin",
        owner_role="my_plugin_owner",
        app_role="my_plugin_app",
        job_role="my_plugin_job",
    )


IDENTIFIERS_THAT_LOOK_ALIKE = (
    "ab",
    "a-b",
    "a-b-c",
    "ab-c",
    "a-bc",
    "app",
    "owner",
    "job",
    "x-app",
    "x-owner",
    "x-job",
    "x-app-app",
    "x-app-job",
    "plugin-x",
    "template1",
)


def test_no_two_plugins_share_a_database_or_role_name_and_none_takes_a_platform_one():
    names = [database_names_for(identifier) for identifier in IDENTIFIERS_THAT_LOOK_ALIKE]
    databases = [name.database for name in names]
    roles = [role for name in names for role in (name.owner_role, name.app_role, name.job_role)]

    assert len(set(databases)) == len(databases)
    assert len(set(roles)) == len(roles)
    assert not {"postgres", "template0", "template1"} & set(databases)
    assert not {"postgres", "plugins_admin", "plugins_backup"} & set(roles)


def test_a_placement_or_removal_with_its_own_database_names_is_accepted():
    placement = DesiredPlacement.model_validate(_placement("forecast", database=_database("forecast")))
    removal = DesiredRemoval.model_validate(_removal("forecast", database=_database("forecast")))

    assert (placement.database.database_name, placement.database.app_role) == ("plugin_forecast", "forecast_app")
    assert removal.database.owner_role == "forecast_owner"


def _other_plugins_names(field):
    other = database_names_for("forecast")
    return {
        "database_name": other.database,
        "owner_role": other.owner_role,
        "app_role": other.app_role,
        "job_role": other.job_role,
    }[field]


@pytest.mark.parametrize(
    "build",
    [
        *(
            pytest.param(lambda field=field: _database(**{field: _other_plugins_names(field)}), id=field)
            for field in NAME_FIELDS
        ),
        pytest.param(lambda: _database("forecast"), id="whole-database"),
    ],
)
@pytest.mark.parametrize(
    "model",
    [
        pytest.param(lambda database: DesiredPlacement.model_validate(_placement(database=database)), id="placement"),
        pytest.param(lambda database: DesiredRemoval.model_validate(_removal(database=database)), id="removal"),
    ],
)
def test_a_placement_or_removal_pointed_at_another_plugins_database_or_role_is_refused(build, model):
    with pytest.raises(ValidationError):
        model(build())


@pytest.mark.parametrize(
    "body",
    [
        pytest.param(_desired_state(_placement(database=_database(app_role="forecast_app"))), id="placement"),
        pytest.param(_desired_state(removals=[_removal(database=_database(owner_role="forecast_owner"))]), id="removal"),
    ],
)
def test_the_name_rule_still_applies_when_the_desired_state_is_read_leniently(body):
    with pytest.raises(ValidationError):
        DesiredState.model_validate_json(json.dumps(body), extra="ignore")


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("connection_limit", 0),
        ("connection_limit", 101),
        ("statement_timeout_seconds", 0),
        ("statement_timeout_seconds", 601),
    ],
)
def test_a_database_limit_outside_the_manifest_bounds_is_refused(field, value):
    with pytest.raises(ValidationError):
        DesiredPlacement.model_validate(_placement(database=_database(**{field: value})))


@pytest.mark.parametrize("host", ["10.0.0.1", "api.example.com:443", "API.example.com", "localhost"])
def test_egress_refuses_a_host_the_manifest_would_refuse(host):
    with pytest.raises(ValidationError):
        DesiredPlacement.model_validate(_placement(egress={"hosts": [host]}))


def test_egress_holds_at_most_the_manifests_number_of_hosts():
    hosts = [f"host{index}.example.com" for index in range(MAX_OUTBOUND_HOSTS + 1)]

    DesiredPlacement.model_validate(_placement(egress={"hosts": hosts[:MAX_OUTBOUND_HOSTS]}))
    with pytest.raises(ValidationError):
        DesiredPlacement.model_validate(_placement(egress={"hosts": hosts}))


def test_a_placement_cannot_be_run_and_removed_at_once():
    with pytest.raises(ValidationError):
        DesiredState.model_validate(_desired_state(_placement(), removals=[_removal(placement_id=1)]))


# ---- the app password ----


def test_the_app_password_never_shows_in_a_repr():
    credentials = RuntimeCredentials.model_validate(_credentials(database={"app_password": APP_PASSWORD}))

    assert APP_PASSWORD not in repr(credentials)
    assert APP_PASSWORD not in str(credentials)
    assert APP_PASSWORD not in repr(credentials.database)


@pytest.mark.parametrize(
    "password",
    [
        APP_PASSWORD[:-1],
        APP_PASSWORD + "A",
        APP_PASSWORD[:-1] + "+",
    ],
)
def test_a_malformed_app_password_is_refused_without_showing_it(password):
    with pytest.raises(ValidationError) as raised:
        RuntimeCredentials.model_validate(_credentials(database={"app_password": password}))

    assert password not in str(raised.value)
    assert password not in repr(raised.value)
    # What the node and django_app put in a log line or an error response from a failed parse.
    assert password not in json.dumps(raised.value.errors(include_input=False, include_url=False))


def test_the_app_password_never_shows_when_its_model_is_validated_alone():
    with pytest.raises(ValidationError) as raised:
        RuntimeDatabaseCredentials.model_validate({"app_password": APP_PASSWORD, "unexpected": APP_PASSWORD})

    assert APP_PASSWORD not in str(raised.value)
    assert APP_PASSWORD not in repr(raised.value)


# ---- which ledger entries a report may carry ----


@pytest.mark.parametrize(
    ("value", "reportable"),
    [
        ("001_places.sql", True),
        ("001_" + "a" * 247 + ".sql", True),
        ("001_" + "a" * 248 + ".sql", False),
        (b"001_places.sql", False),
        (1, False),
        (None, False),
        *((name, False) for name in NOT_PACKAGE_MIGRATIONS),
    ],
)
def test_only_text_naming_a_package_migration_is_reportable(value, reportable):
    assert is_reportable_migration_name(value) is reportable


@pytest.mark.parametrize("name", ["001_places.sql", "001_" + "a" * 248 + ".sql", *NOT_PACKAGE_MIGRATIONS])
def test_a_report_carries_exactly_the_names_that_are_reportable(name):
    report = {"installation_id": INSTALLATION_ID, "state": "ready", "applied_migrations": [name]}

    try:
        DatabaseReport.model_validate(report)
    except ValidationError:
        accepted = False
    else:
        accepted = True

    assert accepted == is_reportable_migration_name(name)


def test_a_report_lists_at_most_one_migration_per_number():
    names = [f"{number:03d}_step.sql" for number in range(MAX_APPLIED_MIGRATIONS)]

    NodeReport.model_validate(_node_report(_placement_report(database=_database_report(applied_migrations=names))))
    with pytest.raises(ValidationError):
        NodeReport.model_validate(
            _node_report(_placement_report(database=_database_report(applied_migrations=[*names, "999_again.sql"])))
        )


# ---- text a plugin writes ----

# A NUL, which Postgres refuses in text and jsonb, and a surrogate: what Python makes of a file
# name that is not UTF-8, which has no UTF-8 form.
PLUGIN_WRITTEN = "data/\udcff\x00name"
STORED = "data/\ufffdname"

PLUGIN_TEXT_PLACES = {
    "placement last_error": (
        lambda text: _node_report(_placement_report(last_error=text)),
        lambda report: report.placements[0].last_error,
    ),
    "log line": (
        lambda text: _node_report(_placement_report(log_tail=["before", text])),
        lambda report: report.placements[0].log_tail[1],
    ),
    "database last_error": (
        lambda text: _node_report(_placement_report(database=_database_report(state="failed", last_error=text))),
        lambda report: report.placements[0].database.last_error,
    ),
    "upgrade last_error": (
        lambda text: _node_report(
            _placement_report(
                upgrade={
                    "upgrade_id": 4,
                    "generation": 0,
                    "stage": "migrating",
                    "step": "migrate",
                    "state": "failed",
                    "last_error": text,
                }
            )
        ),
        lambda report: report.placements[0].upgrade.last_error,
    ),
    "restore last_error": (
        lambda text: _node_report(
            _placement_report(restore={"restore_id": 5, "state": "failed", "step": "restore", "last_error": text})
        ),
        lambda report: report.placements[0].restore.last_error,
    ),
    "removal last_error": (
        lambda text: _node_report(removals=[{"placement_id": 2, "generation": 0, "state": "failed", "last_error": text}]),
        lambda report: report.removals[0].last_error,
    ),
}


@pytest.mark.parametrize(("build", "read"), PLUGIN_TEXT_PLACES.values(), ids=PLUGIN_TEXT_PLACES.keys())
def test_text_a_plugin_wrote_reaches_the_report_without_nul_or_surrogates(build, read):
    report = NodeReport.model_validate(build(PLUGIN_WRITTEN))

    assert read(report) == STORED
    assert read(NodeReport.model_validate_json(report.model_dump_json())) == STORED


@pytest.mark.parametrize(("build", "read"), PLUGIN_TEXT_PLACES.values(), ids=PLUGIN_TEXT_PLACES.keys())
def test_text_read_from_a_node_drops_nul_too(build, read):
    report = NodeReport.model_validate_json(json.dumps(build("a\x00b")), extra="ignore")

    assert read(report) == "ab"


def test_the_length_rule_applies_to_the_cleaned_text():
    error = "x" * MAX_LAST_ERROR_LENGTH

    report = NodeReport.model_validate(_node_report(_placement_report(last_error=error + "\x00")))

    assert report.placements[0].last_error == error
    with pytest.raises(ValidationError):
        NodeReport.model_validate(_node_report(_placement_report(last_error=error + "\udcff")))


def test_a_hook_error_a_plugin_wrote_is_sent_without_nul_or_surrogates():
    result = HookResult(attempt=1, outcome="failed", error=PLUGIN_WRITTEN, duration_ms=5)

    assert HookResult.model_validate_json(result.model_dump_json()).error == STORED
