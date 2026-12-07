"""Secrets injected into a code run are the declared set, never names scanned from the code."""

import pytest

from tables.models import PythonCode
from rbac.models import Organization
from tables.services.converter_service import ConverterService
from tables.services.secrets import secret_service


@pytest.mark.django_db
def test_injected_secret_names_are_the_declaration_not_the_code_references():
    org = Organization.objects.create(name="Org DeclaredInjection")
    declared = secret_service.create(text="sk-declared", org=org, name="DECLARED_KEY")
    secret_service.create(text="sk-scanned", org=org, name="SCANNED_KEY")
    python_code = PythonCode.objects.create(
        code='def main(**kwargs):\n    return get_secret("SCANNED_KEY")\n',
        entrypoint="main",
    )
    python_code.secrets.set([declared])

    data = ConverterService().convert_python_code_to_pydantic(python_code)

    assert data.secret_names == ["DECLARED_KEY"]
