import pytest
from django.test import Client

from tests.settings_tests.test_api_docs_toggle import debug

# Same reason as test_api_docs_toggle.py: nothing here touches the database, but the
# session-scoped autouse flush in tests/conftest.py needs proper test-database setup.
pytestmark = pytest.mark.django_db

RAPIDOC_SCRIPT = "https://cdn.jsdelivr.net/npm/rapidoc@13.1.0/dist/rapidoc-min.js"


def _get_rapidoc_page() -> str:
    # Through the real route, so the template wired in yasg.py is what gets tested.
    with debug(enabled=True):
        return Client().get("/rapidoc/").content.decode()


def test_rapidoc_page_loads_the_pinned_rapidoc_script():
    assert f'src="{RAPIDOC_SCRIPT}"' in _get_rapidoc_page()


def test_rapidoc_page_reads_the_api_schema():
    assert 'spec-url="/api/schema/"' in _get_rapidoc_page()


def test_rapidoc_page_shows_schemas_as_tables():
    assert 'schema-style="table"' in _get_rapidoc_page()


def test_rapidoc_page_does_not_load_swagger_ui():
    assert "SwaggerUIBundle" not in _get_rapidoc_page()
