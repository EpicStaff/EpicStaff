"""The market protocol models: the published schemas are generated from them, and the rules a
market file must follow (protocol version, relative paths, timestamps, versions, keys)."""

import copy
import json

import jsonschema
import pytest
from pydantic import ValidationError

from plugin_fixtures import REPO_ROOT
from epicstaff_plugin.contracts.market import (
    IndexPlugin,
    MarketDocument,
    MarketIndex,
    RevocationList,
    market_json_schemas,
    render_market_json_schemas,
)
from epicstaff_plugin.signing import SecretKey, generate_secret_key

SCHEMA_DIRECTORY = REPO_ROOT / "docs" / "plugins" / "reference" / "market"
KEY = generate_secret_key()

MARKET = {
    "protocol": 1,
    "name": "Acme market",
    "signing_keys": [{"key_id": KEY.public_key.display_id, "public_key": KEY.public_key.to_text(), "status": "active"}],
}
VERSION = {
    "version": "0.1.0",
    "released_at": "2026-11-17T10:00:00Z",
    "package": {"path": "packages/weather/0.1.0.esplugin", "sha256": "a" * 64, "size": 10},
    "platform": {"frame_protocol": 1, "gateway_context": 1, "hook_api": 1},
    "user_permissions": [
        {"action": "read", "description": "Open Weather.", "defaults": {"org_admin": True, "member": True, "viewer": True}}
    ],
}
PLUGIN = {"id": "weather", "name": "Weather", "summary": "Forecasts.", "publisher": {"name": "Acme"}, "versions": [VERSION]}
INDEX = {
    "protocol": 1,
    "market": "Acme market",
    "generated_at": "2026-11-17T10:00:00Z",
    "expires_at": "2026-12-17T10:00:00Z",
    "sequence": 2,
    "revocations_sequence": 1,
    "plugins": [PLUGIN],
}
REVOCATIONS = {
    "protocol": 1,
    "market": "Acme market",
    "generated_at": "2026-11-17T10:00:00Z",
    "sequence": 1,
    "revocations": [
        {"plugin_id": "weather", "versions": ["0.1.0"], "reason": "Leaks data.", "revoked_at": "2026-11-17T11:00:00Z"}
    ],
}
DOCUMENTS = {"market": (MarketDocument, MARKET), "index": (MarketIndex, INDEX), "revocations": (RevocationList, REVOCATIONS)}


def _index_with_version(**changes):
    document = copy.deepcopy(INDEX)
    document["plugins"][0]["versions"][0].update(changes)
    return document


def _refused(model, document):
    with pytest.raises(ValidationError) as refused:
        model.model_validate(document)
    return [".".join(str(part) for part in error["loc"]) for error in refused.value.errors()]


@pytest.mark.parametrize("name", ["market.schema.json", "index.schema.json", "revocations.schema.json"])
def test_the_published_schema_is_the_one_generated_from_the_models(name):
    # Regenerate with: uv run --frozen --project src/store_cli epicstaff-store market schema
    #   --out-dir docs/plugins/reference/market
    assert (SCHEMA_DIRECTORY / name).read_text(encoding="utf-8") == render_market_json_schemas()[name]


@pytest.mark.parametrize("kind", DOCUMENTS)
def test_each_example_file_is_valid(kind):
    model, document = DOCUMENTS[kind]

    model.model_validate(document)


@pytest.mark.parametrize("kind", DOCUMENTS)
@pytest.mark.parametrize("protocol", [2, 0, "1"])
def test_a_protocol_other_than_1_is_refused(kind, protocol):
    model, document = DOCUMENTS[kind]

    assert _refused(model, {**document, "protocol": protocol}) == ["protocol"]


@pytest.mark.parametrize(
    "path",
    [
        "../weather.esplugin",
        "packages/../../weather.esplugin",
        "packages/./weather.esplugin",
        "/packages/weather.esplugin",
        "https://elsewhere.example/weather.esplugin",
        "https:weather.esplugin",
        "//elsewhere.example/weather.esplugin",
        "packages//weather.esplugin",
        "packages\\weather.esplugin",
        "packages/weather.esplugin?download=1",
        "packages/weather.esplugin#top",
        "packages/%2e%2e/weather.esplugin",
        "packages/weather.esplugin/",
        "",
    ],
)
def test_a_package_path_must_stay_inside_the_market(path):
    document = _index_with_version(package={"path": path, "sha256": "a" * 64, "size": 10})

    assert _refused(MarketIndex, document) == ["plugins.0.versions.0.package.path"]


def test_a_package_path_may_carry_build_metadata():
    document = _index_with_version(
        version="0.1.0+build.7",
        package={"path": "packages/weather/0.1.0+build.7.esplugin", "sha256": "a" * 64, "size": 10},
    )

    MarketIndex.model_validate(document)


@pytest.mark.parametrize("sha256", ["A" * 64, "a" * 63, "g" * 64])
def test_a_package_sha256_is_64_lower_case_hex_digits(sha256):
    document = _index_with_version(package={"path": "packages/weather.esplugin", "sha256": sha256, "size": 10})

    assert _refused(MarketIndex, document) == ["plugins.0.versions.0.package.sha256"]


@pytest.mark.parametrize(
    ("document", "model"),
    [
        ({**MARKET, "mirrors": ["https://mirror.example"]}, MarketDocument),
        ({**INDEX, "signed_by_service": True}, MarketIndex),
        ({**INDEX, "plugins": [{**PLUGIN, "rating": 5}]}, MarketIndex),
        (_index_with_version(attestation={"kind": "slsa"}), MarketIndex),
        ({**REVOCATIONS, "notice": "Upgrade now."}, RevocationList),
    ],
    ids=["market", "index", "plugin entry", "version entry", "revocations"],
)
def test_a_field_this_version_does_not_know_is_ignored(document, model):
    model.model_validate(document)


SOURCE = {"repository": "https://git.example.com/acme/weather", "commit": "a" * 40}


@pytest.mark.parametrize(
    ("source", "visibility"),
    [
        ({**SOURCE, "visibility": "private"}, "private"),
        ({**SOURCE, "visibility": "public"}, "public"),
        (SOURCE, None),
    ],
    ids=["private", "public", "absent"],
)
def test_a_source_s_visibility_is_public_private_or_absent(source, visibility):
    index = MarketIndex.model_validate(_index_with_version(source=source))

    assert index.plugins[0].versions[0].source.visibility == visibility


@pytest.mark.parametrize("visibility", ["internal", "Private", "", 1])
def test_any_other_source_visibility_is_refused(visibility):
    document = _index_with_version(source={**SOURCE, "visibility": visibility})

    assert _refused(MarketIndex, document) == ["plugins.0.versions.0.source.visibility"]


def test_a_dumped_source_leaves_out_an_unknown_visibility_rather_than_writing_null():
    index = MarketIndex.model_validate(_index_with_version(source=SOURCE))

    assert "visibility" not in index.plugins[0].versions[0].source.model_dump(mode="json")


@pytest.mark.parametrize(
    ("timestamp", "accepted"),
    [
        ("2026-11-17T10:00:00Z", True),
        ("2026-11-17T10:00:00.123+02:00", True),
        ("2026-11-17T10:00:00", False),
        ("2026-11-17", False),
        ("1763373600", False),
        (1763373600, False),
    ],
)
def test_a_timestamp_is_rfc_3339_with_a_time_zone(timestamp, accepted):
    document = {**REVOCATIONS, "generated_at": timestamp}

    if accepted:
        RevocationList.model_validate(document)
    else:
        assert _refused(RevocationList, document) == ["generated_at"]


@pytest.mark.parametrize("expires_at", ["2026-11-17T10:00:00Z", "2026-11-16T10:00:00Z"])
def test_an_index_must_expire_after_it_was_generated(expires_at):
    assert _refused(MarketIndex, {**INDEX, "expires_at": expires_at}) == [""]


@pytest.mark.parametrize("field", ["sequence", "revocations_sequence"])
@pytest.mark.parametrize("sequence", [0, -1, 2**63, True, "1"])
def test_a_sequence_is_a_positive_64_bit_integer(field, sequence):
    assert _refused(MarketIndex, {**INDEX, field: sequence}) == [field]


def test_an_index_must_name_the_revocations_it_was_published_with():
    without = {key: value for key, value in INDEX.items() if key != "revocations_sequence"}

    assert _refused(MarketIndex, without) == ["revocations_sequence"]


@pytest.mark.parametrize(
    ("revocations_sequence", "named_by_index", "rolled_back"),
    [(1, 2, True), (6, 7, True), (2, 2, False), (3, 2, False)],
    ids=["one older", "older, higher numbers", "the one named", "newer than the one named"],
)
def test_a_revocation_list_older_than_the_one_the_index_names_is_rolled_back(
    revocations_sequence, named_by_index, rolled_back
):
    # A market publishes revocations.json before the index naming it, so a newer list is fine.
    index = MarketIndex.model_validate({**INDEX, "revocations_sequence": named_by_index})
    revocations = RevocationList.model_validate({**REVOCATIONS, "sequence": revocations_sequence})

    assert revocations.rolled_back_for(index) is rolled_back


@pytest.mark.parametrize("second", ["0.1.0", "0.1.0+build.2"])
def test_a_version_listed_twice_is_refused_build_metadata_aside(second):
    document = copy.deepcopy(INDEX)
    document["plugins"][0]["versions"].append({**VERSION, "version": second})

    assert _refused(MarketIndex, document) == ["plugins.0.versions"]


def test_a_plugin_listed_twice_is_refused():
    assert _refused(MarketIndex, {**INDEX, "plugins": [PLUGIN, PLUGIN]}) == ["plugins"]


@pytest.mark.parametrize("model, document", [(MarketIndex, INDEX), (RevocationList, REVOCATIONS)], ids=["index", "revocations"])
def test_index_and_revocations_must_name_their_market(model, document):
    without_market = {key: value for key, value in document.items() if key != "market"}

    assert _refused(model, without_market) == ["market"]
    assert _refused(model, {**document, "market": ""}) == ["market"]


@pytest.mark.parametrize(
    ("versions", "accepted"),
    [(["0.1.0", "0.2.0"], True), ("*", True), ("all", False), ([], False)],
)
def test_a_revocation_names_versions_or_every_version(versions, accepted):
    document = copy.deepcopy(REVOCATIONS)
    document["revocations"][0]["versions"] = versions

    if accepted:
        RevocationList.model_validate(document)
    else:
        with pytest.raises(ValidationError):
            RevocationList.model_validate(document)


def test_a_signing_key_id_must_be_its_public_key_s():
    other = generate_secret_key().public_key
    key = {"key_id": other.display_id, "public_key": KEY.public_key.to_text(), "status": "active"}

    assert _refused(MarketDocument, {**MARKET, "signing_keys": [key]}) == ["signing_keys.0"]


def test_a_market_needs_an_active_key():
    key = {**MARKET["signing_keys"][0], "status": "retiring"}

    assert _refused(MarketDocument, {**MARKET, "signing_keys": [key]}) == ["signing_keys"]


def test_a_signing_key_listed_twice_is_refused():
    assert _refused(MarketDocument, {**MARKET, "signing_keys": MARKET["signing_keys"] * 2}) == ["signing_keys"]


def test_the_active_key_is_found_by_key_id_and_not_when_retiring():
    retiring = generate_secret_key()
    document = MarketDocument.model_validate(
        {
            **MARKET,
            "signing_keys": [
                *MARKET["signing_keys"],
                {"key_id": retiring.public_key.display_id, "public_key": retiring.public_key.to_text(), "status": "retiring"},
            ],
        }
    )

    assert document.active_key(KEY.public_key.display_id) == KEY.public_key
    assert document.active_key(retiring.public_key.display_id) is None


def _market_listing(*entries):
    return MarketDocument.model_validate(
        {
            **MARKET,
            "signing_keys": [
                {"key_id": key.public_key.display_id, "public_key": key.public_key.to_text(), "status": status}
                for key, status in entries
            ],
        }
    )


@pytest.mark.parametrize("status", ["active", "retiring"])
def test_a_listed_key_is_found_in_any_status(status):
    other = generate_secret_key()
    document = _market_listing((other, "active"), (KEY, status))

    listed = document.listed_key(KEY.public_key)

    assert (listed.public_key, listed.status) == (KEY.public_key.to_text(), status)


def test_a_key_sharing_a_listed_key_s_id_is_not_listed():
    same_id = SecretKey(key_id=KEY.key_id, seed=generate_secret_key().seed).public_key

    assert MarketDocument.model_validate(MARKET).listed_key(same_id) is None


def test_a_key_the_market_does_not_list_is_not_found():
    assert MarketDocument.model_validate(MARKET).listed_key(generate_secret_key().public_key) is None


@pytest.mark.parametrize(
    ("statuses", "rotating"),
    [(["active"], False), (["active", "active"], False), (["retiring", "active"], True)],
)
def test_a_market_is_rotating_while_it_lists_a_retiring_key(statuses, rotating):
    keys = [KEY, generate_secret_key()][: len(statuses)]

    assert _market_listing(*zip(keys, statuses, strict=True)).rotating is rotating


def test_another_key_with_the_listed_key_s_id_is_not_the_active_key():
    same_id = SecretKey(key_id=KEY.key_id, seed=generate_secret_key().seed).public_key
    document = MarketDocument.model_validate(MARKET)

    assert document.active_key(same_id.display_id) != same_id


@pytest.mark.parametrize(
    ("versions", "channel", "expected"),
    [
        ([("0.9.0", "stable"), ("0.10.0", "stable"), ("1.0.0", "beta")], "stable", "0.10.0"),
        ([("1.0.0-rc.1", "stable"), ("0.9.0", "stable")], "stable", "1.0.0-rc.1"),
        ([("0.9.0", "stable"), ("1.0.0", "beta")], "beta", "1.0.0"),
        ([("1.0.0", "beta")], "stable", None),
    ],
)
def test_the_latest_version_of_a_channel_is_the_highest_in_semver_order(versions, channel, expected):
    plugin = MarketIndex.model_validate(
        {
            **INDEX,
            "plugins": [
                {**PLUGIN, "versions": [{**VERSION, "version": version, "channel": entry_channel} for version, entry_channel in versions]}
            ],
        }
    ).plugins[0]

    latest = plugin.latest_version(channel)

    assert (latest.version if latest else None) == expected


@pytest.mark.parametrize(
    ("wanted", "expected"),
    [
        ("0.10.0", ("0.10.0", "packages/weather/0.10.0.esplugin")),
        ("0.10.0+build.7", ("0.10.0", "packages/weather/0.10.0.esplugin")),
        ("1.0.0+build.2", ("1.0.0+build.1", "packages/weather/1.0.0+build.1.esplugin")),
        ("1.1.0-rc.1", ("1.1.0-rc.1", "packages/weather/1.1.0-rc.1.esplugin")),
        ("0.9.0", None),
        ("1.1.0", None),
        ("0.1", None),
        ("", None),
        ("v0.10.0", None),
    ],
    ids=[
        "exact",
        "build metadata only in the request",
        "build metadata differs",
        "beta found, channel left to the caller",
        "missing",
        "the release of a listed pre-release",
        "not semver",
        "empty",
        "prefixed",
    ],
)
def test_a_version_is_found_by_semver_identity_build_metadata_aside(wanted, expected):
    listed = [("0.10.0", "stable"), ("1.0.0+build.1", "stable"), ("1.1.0-rc.1", "beta")]
    plugin = MarketIndex.model_validate(
        {
            **INDEX,
            "plugins": [
                {
                    **PLUGIN,
                    "versions": [
                        {
                            **VERSION,
                            "version": version,
                            "channel": channel,
                            "package": {**VERSION["package"], "path": f"packages/weather/{version}.esplugin"},
                        }
                        for version, channel in listed
                    ],
                }
            ],
        }
    ).plugins[0]

    found = plugin.find_version(wanted)

    assert ((found.version, found.package.path) if found else None) == expected



PERMISSION = VERSION["user_permissions"][0]


def _access(count):
    return [{"resource_type": f"type_{position}", "actions": ["read"], "reason": "Reads it."} for position in range(count)]


def _hosts(count):
    return [{"host": f"host{position}.example.com", "reason": "Calls it."} for position in range(count)]


def _revocations(count):
    return {**REVOCATIONS, "revocations": REVOCATIONS["revocations"] * count}


def _revoked_versions(count):
    revocation = {**REVOCATIONS["revocations"][0], "versions": [f"0.0.{patch}" for patch in range(count)]}
    return {**REVOCATIONS, "revocations": [revocation]}


@pytest.mark.parametrize(
    ("model", "document_with", "cap", "location"),
    [
        (MarketIndex, lambda count: _index_with_version(access=_access(count)), 100, "plugins.0.versions.0.access"),
        (MarketIndex, lambda count: _index_with_version(user_permissions=[PERMISSION] * count), 6, "plugins.0.versions.0.user_permissions"),
        (MarketIndex, lambda count: _index_with_version(outbound_hosts=_hosts(count)), 100, "plugins.0.versions.0.outbound_hosts"),
        (RevocationList, _revocations, 10_000, "revocations"),
        (RevocationList, _revoked_versions, 1_000, "revocations.0.versions.list[constrained-str]"),
    ],
    ids=["access", "user_permissions", "outbound_hosts", "revocations", "revoked versions"],
)
def test_every_list_a_reader_validates_is_capped(model, document_with, cap, location):
    model.model_validate(document_with(cap))

    assert location in _refused(model, document_with(cap + 1))


# A list without a cap lets one signed file make a reader check millions of items.
UNCAPPED_LISTS = {
    ("EpicStaff market index, protocol 1", "plugins"): "read entry by entry, bounded by the file cap",
    ("IndexPlugin", "versions"): "read entry by entry, bounded by the file cap",
}


def _uncapped_lists(schema):
    """(owner, property) of every array without `maxItems`; the owner is a `$defs` name or the
    schema's title."""
    found = []

    def walk(node, owner, property_name):
        if isinstance(node, list):
            for item in node:
                walk(item, owner, property_name)
            return
        if not isinstance(node, dict):
            return
        node_type = node.get("type")
        if (node_type == "array" or (isinstance(node_type, list) and "array" in node_type)) and "maxItems" not in node:
            found.append((owner, property_name))
        for key, value in node.items():
            if key == "$defs":
                for name, definition in value.items():
                    walk(definition, name, None)
            elif key == "properties":
                for name, property_schema in value.items():
                    walk(property_schema, owner, name)
            else:
                walk(value, owner, property_name)

    walk(schema, schema["title"], None)
    return found


def test_every_list_in_the_market_files_is_capped_but_the_ones_read_entry_by_entry():
    uncapped = [found for schema in market_json_schemas().values() for found in _uncapped_lists(schema)]

    assert sorted(uncapped) == sorted(UNCAPPED_LISTS)


ICON = {"path": "packages/weather/media/icon.svg", "sha256": "b" * 64, "size": 100}
SCREENSHOT = {"path": "packages/weather/media/forecast.png", "sha256": "c" * 64, "size": 100, "caption": "The forecast."}


def _index_with_plugin(**changes):
    document = copy.deepcopy(INDEX)
    document["plugins"][0].update(changes)
    return document


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("icon", {**ICON, "path": "packages/weather/media/icon.png"}),
        ("icon", {**ICON, "size": 64 * 1024}),
        ("screenshots", [{**SCREENSHOT, "path": f"packages/weather/media/shot{extension}"} for extension in (".png", ".jpg", ".jpeg", ".webp")]),
        ("screenshots", [{**SCREENSHOT, "size": 1024 * 1024}]),
        ("screenshots", [SCREENSHOT] * 10),
    ],
    ids=["png icon", "icon at its cap", "every screenshot format", "screenshot at its cap", "ten screenshots"],
)
def test_images_within_their_kind_s_rules_are_accepted(field, value):
    plugin = MarketIndex.model_validate(_index_with_plugin(**{field: value})).plugins[0]

    assert getattr(plugin, field) is not None


@pytest.mark.parametrize(
    ("changes", "location"),
    [
        ({"icon": {**ICON, "path": "packages/weather/media/icon.jpg"}}, "plugins.0.icon"),
        ({"icon": {**ICON, "path": "packages/weather/media/icon.SVG"}}, "plugins.0.icon"),
        ({"icon": {**ICON, "path": "packages/weather/media/icon"}}, "plugins.0.icon"),
        ({"icon": {**ICON, "size": 64 * 1024 + 1}}, "plugins.0.icon"),
        ({"icon": {**ICON, "size": 0}}, "plugins.0.icon.size"),
        ({"icon": {**ICON, "path": "../icon.svg"}}, "plugins.0.icon.path"),
        ({"icon": {**ICON, "sha256": "B" * 64}}, "plugins.0.icon.sha256"),
        ({"icon": "packages/weather/media/icon.svg"}, "plugins.0.icon"),
        ({"screenshots": [{**SCREENSHOT, "path": "packages/weather/media/shot.svg"}]}, "plugins.0.screenshots.0"),
        ({"screenshots": [{**SCREENSHOT, "path": "packages/weather/media/shot.gif"}]}, "plugins.0.screenshots.0"),
        ({"screenshots": [{**SCREENSHOT, "size": 1024 * 1024 + 1}]}, "plugins.0.screenshots.0"),
        ({"screenshots": [{**SCREENSHOT, "path": "packages/../media/shot.png"}]}, "plugins.0.screenshots.0.path"),
        ({"screenshots": [{**SCREENSHOT, "caption": "x" * 161}]}, "plugins.0.screenshots.0.caption"),
        ({"screenshots": [{**SCREENSHOT, "caption": "two\nlines"}]}, "plugins.0.screenshots.0.caption"),
        ({"screenshots": [SCREENSHOT] * 11}, "plugins.0.screenshots"),
        ({"screenshots": ["packages/weather/media/forecast.png"]}, "plugins.0.screenshots.0"),
    ],
    ids=[
        "icon of a screenshot format",
        "icon extension in upper case",
        "icon without an extension",
        "icon over 64 KiB",
        "empty icon",
        "icon outside the market",
        "icon sha256 in upper case",
        "icon as a bare path",
        "svg screenshot",
        "gif screenshot",
        "screenshot over 1 MiB",
        "screenshot outside the market",
        "caption over 160 characters",
        "caption of two lines",
        "eleven screenshots",
        "screenshot as a bare path",
    ],
)
def test_an_image_breaking_its_kind_s_rules_is_refused(changes, location):
    assert location in _refused(MarketIndex, _index_with_plugin(**changes))


DECLARED = {"repository": "https://github.com/acme/weather", "commit": "89abcdef0123456789abcdef0123456789abcdef"}
INDEX_SCHEMA = jsonschema.Draft202012Validator(json.loads((SCHEMA_DIRECTORY / "index.schema.json").read_text()))


@pytest.mark.parametrize(
    "changes",
    [
        {},
        {"build": None},
        {"source": SOURCE, "build": {"by": "market"}},
        {"build": {"by": "market"}},
        {"build": {"by": "market", "declared_source": None}},
        {"build": {"by": "developer"}},
        {"build": {"by": "developer", "declared_source": DECLARED}},
        {"source": None, "build": {"by": "developer"}},
        {"build": {"by": "developer", "signed_by_key": "K1"}},
    ],
    ids=[
        "not stated",
        "null",
        "market with source",
        "market without source",
        "market with null declaration",
        "developer",
        "developer with declaration",
        "developer with null source",
        "unknown build field",
    ],
)
def test_a_version_build_the_rules_allow_is_read_by_the_model_and_the_published_schema(changes):
    document = _index_with_version(**changes)

    MarketIndex.model_validate(document)
    INDEX_SCHEMA.validate(document)


@pytest.mark.parametrize(
    ("changes", "location"),
    [
        ({"source": SOURCE, "build": {"by": "developer"}}, "plugins.0.versions.0"),
        ({"source": SOURCE, "build": {"by": "developer", "declared_source": DECLARED}}, "plugins.0.versions.0"),
        ({"build": {"by": "market", "declared_source": DECLARED}}, "plugins.0.versions.0.build"),
        ({"build": {"by": 5}}, "plugins.0.versions.0.build.by"),
        ({"build": {"by": None}}, "plugins.0.versions.0.build.by"),
        ({"build": {}}, "plugins.0.versions.0.build.by"),
        ({"build": "developer"}, "plugins.0.versions.0.build"),
        (
            {"build": {"by": "developer", "declared_source": {**DECLARED, "commit": "v1.0.0"}}},
            "plugins.0.versions.0.build.declared_source.commit",
        ),
        (
            {"build": {"by": "developer", "declared_source": {"repository": DECLARED["repository"]}}},
            "plugins.0.versions.0.build.declared_source.commit",
        ),
    ],
    ids=[
        "developer with source",
        "developer with source and declaration",
        "declaration on a market build",
        "builder not a string",
        "null builder",
        "no builder",
        "not an object",
        "declared commit not a commit",
        "declared commit missing",
    ],
)
def test_a_version_build_breaking_a_rule_is_refused_by_the_model_and_the_published_schema(changes, location):
    document = _index_with_version(**changes)

    assert _refused(MarketIndex, document) == [location]
    assert not INDEX_SCHEMA.is_valid(document)


def test_a_dumped_build_leaves_out_an_absent_declaration_rather_than_writing_null():
    index = MarketIndex.model_validate(_index_with_version(build={"by": "developer"}))

    assert index.plugins[0].versions[0].build.model_dump(mode="json") == {"by": "developer"}


def test_a_declared_repository_is_an_https_url():
    # As for every URL of the protocol, https is the model's rule; the schema caps the length only.
    declared = {**DECLARED, "repository": "http://github.com/acme/weather"}

    assert _refused(MarketIndex, _index_with_version(build={"by": "developer", "declared_source": declared})) == [
        "plugins.0.versions.0.build.declared_source.repository"
    ]


@pytest.mark.parametrize(
    "build",
    [
        {"by": "ci"},
        {"by": "Market"},
        {"by": "ci", "declared_source": DECLARED},
        {"by": "ci", "declared_source": "anything a later protocol says"},
    ],
    ids=["new builder", "other case", "new builder with a declaration", "new builder with a new shape"],
)
@pytest.mark.parametrize("source", [None, SOURCE], ids=["no source", "source"])
def test_a_builder_this_protocol_does_not_know_reads_as_not_stated_and_keeps_the_version(build, source):
    document = _index_with_version(build=build, **({"source": source} if source else {}))

    version = MarketIndex.model_validate(document).plugins[0].versions[0]

    assert version.build is None
    assert (version.source is not None) == (source is not None)
    INDEX_SCHEMA.validate(document)


@pytest.mark.parametrize(
    "changes",
    [
        {},
        {"source": SOURCE, "build": {"by": "market"}},
        {"build": {"by": "developer"}},
        {"build": {"by": "developer", "declared_source": DECLARED}},
    ],
    ids=["not stated", "market", "developer", "developer with declaration"],
)
def test_a_plugin_entry_round_trips_through_its_json_dump_with_its_build(changes):
    # EpicStaff stores a listing as `IndexPlugin.model_dump(mode="json")` and reads it back.
    plugin = MarketIndex.model_validate(_index_with_version(**changes)).plugins[0]

    stored = plugin.model_dump(mode="json")
    read_back = IndexPlugin.model_validate(stored)

    assert read_back == plugin
    assert read_back.versions[0].build == plugin.versions[0].build
