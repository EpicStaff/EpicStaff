"""A plugin source as `pack` and `validate` read it: the Weather sample is a valid backend plugin,
and the secret scan reads exactly the files `pack` would take."""

from epicstaff_plugin.package_layout import SECRET_PROBLEM
from epicstaff_plugin.testing import service_account_key, write_runtime_file
from epicstaff_store.package_source import collect_source
from plugin_fixtures import WEATHER_SAMPLE


def test_the_sample_source_is_a_valid_backend_plugin():
    source = collect_source(WEATHER_SAMPLE, None)
    contents = source.describe()

    assert source.problems(contents, require_sdk_pin=False) == []
    assert source.manifest.version == "0.7.0"
    hooks = source.manifest.hooks
    assert (hooks.install, hooks.upgrade, hooks.org_removed) == (True, True, True)
    assert source.manifest.hooks.timeouts_seconds is None
    assert source.manifest.database is not None
    assert [path for path in contents if path.startswith("database/")] == [
        "database/migrations/001_weather.sql",
        "database/migrations/002_retention.sql",
        "database/migrations/003_place_conditions.sql",
    ]
    assert [(host.host, host.reason) for host in source.manifest.outbound_hosts] == [
        ("geocoding-api.open-meteo.com", "Looks up places by name when someone adds a saved place."),
        ("api.open-meteo.com", "Looks up the current temperature of saved places."),
    ]
    assert source.manifest.limits.model_dump(exclude_none=True) == {
        "memory_mb": 256,
        "db_connections": 3,
        "statement_timeout_seconds": 10,
    }
    assert {declaration.resource_type: declaration.actions for declaration in source.manifest.access} == {
        "flows": ["read", "create", "update", "use"],
        "files": ["read", "create"],
        "secrets": ["read", "create", "use"],
        "llm_configs": ["read", "create"],
    }
    assert source.manifest.user_permission_defaults("org_admin") == ["read", "update", "delete"]
    assert source.manifest.user_permission_defaults("member") == ["read", "update"]
    assert source.manifest.user_permission_defaults("viewer") == []
    assert [public_path.model_dump(mode="json") for public_path in source.manifest.public_paths] == [
        {"path": "/api/ping", "match": "exact", "methods": ["GET"], "rate_limit_per_minute": 60, "max_body_kb": 0},
        {
            "path": "/api/demo-provider",
            "match": "exact",
            "methods": ["GET"],
            "rate_limit_per_minute": 30,
            "max_body_kb": 0,
        },
    ]


def test_the_source_scan_reads_the_files_pack_would_take(weather_source, signer):
    write_runtime_file(weather_source / "backend" / "src" / "weather-development-runtime.json", signer=signer)
    (weather_source / "database" / "migrations" / "004_notes.sql").write_text(f"-- {service_account_key()}\n")
    # Outside backend/ and database/: never packed, so never scanned.
    write_runtime_file(weather_source / "weather-development-runtime.json", signer=signer)

    problems = collect_source(weather_source, None).secret_problems()

    assert [(problem.loc, problem.message) for problem in problems] == [
        ("package.backend/src/weather-development-runtime.json", SECRET_PROBLEM),
        ("package.database/migrations/004_notes.sql", SECRET_PROBLEM),
    ]


def test_the_weather_sample_holds_no_secret(weather_source):
    assert collect_source(weather_source, None).secret_problems() == []
