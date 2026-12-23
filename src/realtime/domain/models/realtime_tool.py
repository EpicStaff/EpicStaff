from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, field_validator


class ToolParameters(BaseModel):
    properties: dict[str, Any]
    required: list[str] = []
    type: Literal["object"] = "object"


class RealtimeTool(BaseModel):
    # Assigning a description must cut it to the limit too.
    model_config = ConfigDict(validate_assignment=True)

    name: str
    description: str = ""
    parameters: ToolParameters
    type: Literal["function"] = "function"

    @field_validator("description")
    @classmethod
    def cut_to_provider_limit(cls, description: str) -> str:
        """Providers reject tool descriptions over 1024 characters."""
        if len(description) > 1024:
            return description[:1021].strip() + "..."
        return description
