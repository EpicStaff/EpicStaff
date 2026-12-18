"""RunPythonCodeService submits each execution under its organization's scope.

The sandbox caps how many executions one organization has in flight, keyed by the
`scope` field of the submission. That value comes from the trusted `org_id` crew got
from Django, never from the code's own globals, so an author cannot run under another
organization's share.
"""

import pytest

pytestmark = pytest.mark.asyncio


async def test_run_code_submits_the_organization_as_its_scope(
    run_code, sandbox, make_python_code_data
):
    await run_code(
        python_code_data=make_python_code_data(org_id=7, global_kwargs={"org_id": 99}),
        inputs={},
        additional_global_kwargs={"org_id": 98},
    )

    assert sandbox.submitted["scope"] == "7"
