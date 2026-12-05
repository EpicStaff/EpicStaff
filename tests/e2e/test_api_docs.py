"""The API docs: the OpenAPI schema groups every operation under a tag, and Swagger UI is served.

The docs are served only when Django runs with DEBUG on (`api/schema/`, `swagger/`); a stack without them
answers 404 and the tests skip. Every path belongs to a group of the project's grouping table; "Other" is the
catch-all for a path nobody grouped, so an operation tagged with it is a defect (see the swagger grouping rule).
"""

import pytest

from helpers.api import ApiClient

CATCH_ALL_TAG = "Other"
HTTP_METHODS = {"get", "put", "post", "delete", "options", "head", "patch", "trace"}
SCHEMA_TIMEOUT_SECONDS = 180


@pytest.fixture(scope="module")
def schema(superadmin_client: ApiClient) -> dict:
    response = superadmin_client.get(
        "/api/schema/", params={"format": "json"}, expect=(200, 404), timeout=SCHEMA_TIMEOUT_SECONDS
    )
    if response.status_code == 404:
        pytest.skip("the API docs are served only with DJANGO_DEBUG on")
    return response.json()


def operations(schema: dict) -> list[tuple[str, str, dict]]:
    return [
        (path, method, operation)
        for path, path_item in schema["paths"].items()
        for method, operation in path_item.items()
        if method in HTTP_METHODS
    ]


def test_schema_is_openapi_with_operations(schema: dict) -> None:
    assert schema["openapi"].startswith("3.")
    assert schema["info"]["title"] == "EpicStaff API"
    assert operations(schema)


def test_every_operation_has_exactly_one_tag(schema: dict) -> None:
    untagged = [
        f"{method.upper()} {path}"
        for path, method, operation in operations(schema)
        if len(operation.get("tags", [])) != 1
    ]
    assert not untagged, f"operations without exactly one tag: {untagged}"


@pytest.mark.xfail(
    strict=True,
    reason="Product defect: POST /api/internal/user-actions/ is in the catch-all 'Other' group of the API docs",
)
def test_no_operation_is_in_the_catch_all_group(schema: dict) -> None:
    ungrouped = [
        f"{method.upper()} {path}"
        for path, method, operation in operations(schema)
        if CATCH_ALL_TAG in operation["tags"]
    ]
    assert not ungrouped, f"operations tagged {CATCH_ALL_TAG!r}, group them in the tag map: {ungrouped}"


def test_every_used_tag_is_declared_in_the_tag_list(schema: dict) -> None:
    declared = {tag["name"] for tag in schema["tags"]}
    used = {tag for _, _, operation in operations(schema) for tag in operation["tags"]}
    assert used <= declared, f"tags used but not declared (they have no place in the docs' order): {used - declared}"


def test_swagger_ui_page_is_served(superadmin_client: ApiClient, schema: dict) -> None:
    response = superadmin_client.get("/swagger/")
    assert "text/html" in response.headers["Content-Type"]
    assert "swagger" in response.text.lower()
