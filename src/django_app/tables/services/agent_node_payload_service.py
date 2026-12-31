from __future__ import annotations

from agents.services.node_surface_service import NodeSurfaceService
from ai_models.services.org_default_model_resolver import OrgDefaultModelResolver
from src.shared.models import AgentNodeData, AgentNodeTaskData, CombinedSurfaceData
from src.shared.models.storage_scope import StorageAccessEntry
from tables.models.graph_models import AgentNode
from tables.services.base_node_payload_service import BaseNodePayloadService
from tables.services.machine_file_access.flow_files import FlowFilesOfRun


class AgentNodePayloadService(BaseNodePayloadService):
    """Builds the fully-hydrated AgentNodeData payload consumed by the agent service.

    Single boundary for "everything the agent needs" for an agent node: agent
    definition (with hydrated LLM credentials), the tool/collection/s3
    resource pools derived from the node's combined surface, and its ordered
    sub-tasks with context resolved to task names.
    """

    def build_agent_node_data(
        self,
        agent_node: AgentNode,
        node_name: str,
        graph_id: int | None,
        session_id: int | None,
        org_id: int | None = None,
        storage_access_by_key: dict[str, list[StorageAccessEntry]] | None = None,
        *,
        flow_files: FlowFilesOfRun | None = None,
        default_model_resolver: OrgDefaultModelResolver,
    ) -> AgentNodeData:
        combined_surface = CombinedSurfaceData(
            **NodeSurfaceService.build_combined_surface(agent_node)
        )
        resources = self._build_surface_resources(
            combined_surface, graph_id, session_id, org_id, storage_access_by_key, flow_files
        )

        return AgentNodeData(
            node_name=node_name,
            agent_definition=self._build_agent_definition_data(
                agent_node.agent_definition, default_model_resolver=default_model_resolver
            ),
            input_map=agent_node.input_map or {},
            output_variable_path=agent_node.output_variable_path,
            surface=combined_surface,
            tools=resources.tools,
            collections=self._build_collection_pool(combined_surface),
            s3_files=resources.s3_files,
            storage_access_key=resources.storage_access_key,
            tasks=[
                AgentNodeTaskData(
                    name=task.name,
                    order=task.order,
                    instructions=task.instructions,
                    output_schema=task.output_schema or {},
                    context_tasks=[context_task.name for context_task in task.context_tasks.all()],
                )
                for task in agent_node.tasks.all()
            ],
        )
