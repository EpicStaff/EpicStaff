from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from .approval import ResumeData
from .graph_nodes import GraphData, SubGraphData
from .storage_scope import StorageAccessEntry, StorageCredentials


class SessionData(BaseModel):
    id: int
    org_id: int
    graph: "GraphData"
    unique_subgraph_list: list[SubGraphData] = []
    initial_state: dict[str, Any] = {}
    output_state: dict[str, Any] = {}
    # The compiled file access of every machine in the session and its sub-flows, once
    # per `storage_access_key`; the nodes carry only the key.
    storage_access_by_key: dict[str, list[StorageAccessEntry]] = {}
    # One temporary account per key of `storage_access_by_key` that storage-using code
    # names. Only the published copy holds them.
    storage_credentials_by_access_key: dict[str, StorageCredentials] = {}
    run_type: str = ""
    # Per-run token hard stop from the run-session API; None falls back to crew's CREW_TOKEN_BUDGET.
    token_budget: int | None = Field(default=None, gt=0)
    # Set only when the session continues after a Human approval decision.
    resume: ResumeData | None = None

    audit_retention_days: int


class TokenUsage(BaseModel):
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    successful_requests: int = 0
    cached_prompt_tokens: int = 0
    cache_write_prompt_tokens: int = 0
    total_cost_usd: float = 0.0


class GraphSessionMessageData(BaseModel):
    session_id: int
    name: str
    execution_order: int
    timestamp: str
    message_data: dict
    uuid: str = ""
    node_type: str = ""

    model_config = ConfigDict(from_attributes=True)


class StopSessionMessage(BaseModel):
    session_id: int

    model_config = ConfigDict(from_attributes=True)


class WebhookEventData(BaseModel):
    path: str
    payload: dict
    config_id: str | None = None


class ScheduleEventData(BaseModel):
    node_id: int
    graph_id: int
    trigger_type: Literal["schedule"] = "schedule"

    model_config = ConfigDict(from_attributes=True)


class StorageMutation(BaseModel):
    op: str
    path: str


class StorageMutationEvent(BaseModel):
    execution_id: str
    org_prefix: str
    session_id: int | None = None
    mutations: list[StorageMutation]
