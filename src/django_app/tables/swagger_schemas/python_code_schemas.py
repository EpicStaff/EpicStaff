from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiExample, OpenApiResponse

from tables.serializers.serializers import RunPythonCodeSerializer
from tables.swagger_schemas.common_schemas import error_example

RUN_PYTHON_CODE_POST = {
    "summary": "Run Python Code",
    "description": (
        "Test-runs Python code with the provided variables and returns an execution ID "
        "to track the run. Send exactly one of `target` or `python_code_id`.\n\n"
        "`target` names a code slot of a node in the active organization and runs it "
        "the way a real flow run would, including storage access when the node uses "
        "storage: the graph's attached files plus a writable folder "
        "`test-runs/<type>-<id>/`, reused across test runs of that node.\n\n"
        "`python_code_id` runs the bare code without any node settings such as storage.\n\n"
        "Requires UPDATE on flows; a trigger node's slot (`webhook_trigger_node`) also "
        "requires USE on flows."
    ),
    "request": RunPythonCodeSerializer,
    "examples": [
        OpenApiExample(
            "Run a python node",
            value={"target": {"type": "python_node", "id": 42}, "variables": {"x": 1}},
            request_only=True,
        ),
        OpenApiExample(
            "Run bare code",
            value={"python_code_id": 7, "variables": {"x": 1}},
            request_only=True,
        ),
    ],
    "responses": {
        200: OpenApiResponse(
            response=OpenApiTypes.STR,
            description="Python code execution started successfully",
            examples=[
                OpenApiExample(
                    "Execution started",
                    value={"execution_id": "14-09-2026_19-01-11-924@e66d"},
                    description="Format: DD-MM-YYYY_HH-MM-SS-mmm@<4 hex chars>",
                    response_only=True,
                ),
            ],
        ),
        400: OpenApiResponse(
            response=OpenApiTypes.STR,
            description=(
                "Bad Request: both or neither of `target` and `python_code_id`, an unknown "
                "target type, a target or code not found in the active organization, or "
                "code that reads an undeclared secret."
            ),
            examples=[
                OpenApiExample(
                    "Both or neither given",
                    value=error_example(
                        "invalid", "Provide exactly one of `target` or `python_code_id`."
                    ),
                    response_only=True,
                ),
                OpenApiExample(
                    "Target not found",
                    value=error_example(
                        "invalid", 'target: Invalid pk "42" - object does not exist.'
                    ),
                    response_only=True,
                ),
            ],
        ),
        403: OpenApiResponse(
            response=OpenApiTypes.STR,
            description=(
                "The caller lacks Flows update permission in the active organization, or "
                "lacks Flows use permission for a trigger node's target."
            ),
        ),
        429: OpenApiResponse(
            description=(
                "The caller started too many test runs: both request forms share one "
                "per-user limit (DJANGO_RUN_PYTHON_CODE_THROTTLE_RATE), which a personal "
                "API key shares with its owner. Retry after the `Retry-After` seconds."
            ),
        ),
    },
}
