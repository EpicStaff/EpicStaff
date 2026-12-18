from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import CheckConstraint
from rbac.models.org_scoped import OrgScopedModel

from tables.models.base_models import (
    AbstractDefaultFillableModel,
    DefaultBaseModel,
    Process,
    SoftDeleteFields,
    soft_delete_consistency_constraint,
)


class DefaultCrewConfig(DefaultBaseModel):
    embedding_config = models.ForeignKey(
        "ai_models.EmbeddingConfig",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        default=None,
    )
    manager_llm_config = models.ForeignKey(
        "ai_models.LLMConfig",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        default=None,
        related_name="default_manager_crews",
    )
    process = models.CharField(max_length=255, choices=Process.choices, default=Process.SEQUENTIAL)
    memory = models.BooleanField(default=False)
    max_rpm = models.IntegerField(null=True, default=100)
    cache = models.BooleanField(default=False)
    default_temperature = models.FloatField(default=0.7, null=False)

    def __str__(self):
        return "Default Crew Config"


class DefaultAgentConfig(DefaultBaseModel):
    max_iter = models.IntegerField(null=True, default=20)
    max_rpm = models.IntegerField(null=True, default=100)
    max_execution_time = models.IntegerField(null=True, default=True)
    memory = models.BooleanField(default=False)
    allow_delegation = models.BooleanField(default=False)
    cache = models.BooleanField(default=False)
    allow_code_execution = models.BooleanField(default=False)
    max_retry_limit = models.IntegerField(default=2)
    respect_context_window = models.BooleanField(default=True)
    default_temperature = models.FloatField(default=0.8, null=False)

    llm_config = models.ForeignKey(
        "ai_models.LLMConfig",
        on_delete=models.SET_NULL,
        related_name="default_agent_config",
        null=True,
        default=None,
    )
    fcm_llm_config = models.ForeignKey(
        "ai_models.LLMConfig",
        on_delete=models.SET_NULL,
        related_name="default_agent_fcm_config",
        null=True,
        default=None,
    )

    def get_default_temperature(self) -> int:
        return self.default_temperature or DefaultCrewConfig.load().default_temperature

    def __str__(self):
        return "Default Agent Config"


class Agent(OrgScopedModel, AbstractDefaultFillableModel):
    """
    DEPRECATED: Agent is deprecated. Use agents.AgentDefinition + AgentNode instead.
    New flows must not create Agent rows; this model exists only for backward
    compatibility with existing crews.
    """

    tags = models.ManyToManyField(to="AgentTag", blank=True, default=[])
    role = models.TextField()
    goal = models.TextField()
    backstory = models.TextField()
    max_iter = models.IntegerField(default=None, null=True)
    max_rpm = models.IntegerField(default=None, null=True)
    max_execution_time = models.IntegerField(default=None, null=True)
    memory = models.BooleanField(default=None, null=True)
    allow_delegation = models.BooleanField(default=None, null=True)
    cache = models.BooleanField(default=None, null=True)
    allow_code_execution = models.BooleanField(default=None, null=True)
    max_retry_limit = models.IntegerField(default=None, null=True)
    respect_context_window = models.BooleanField(default=None, null=True)
    default_temperature = models.FloatField(default=None, null=True)
    knowledge_collection = models.ForeignKey(
        "SourceCollection", on_delete=models.SET_NULL, blank=True, null=True
    )

    llm_config = models.ForeignKey(
        "ai_models.LLMConfig",
        on_delete=models.SET_NULL,
        null=True,
        related_name="llm_agents",
        default=None,
    )
    fcm_llm_config = models.ForeignKey(
        "ai_models.LLMConfig",
        on_delete=models.SET_NULL,
        null=True,
        related_name="fcm_agents",
        default=None,
    )

    def get_default_model(self):
        return DefaultAgentConfig.load()

    def get_crew_temperature(self, crew_id: int | None) -> float | None:
        if crew_id is not None:
            crew_temperature = Crew.objects.get(id=crew_id).default_temperature
            return crew_temperature
        return None

    def fill_with_defaults(self, crew_id: int | None, crew_temperature: float | None = None):
        if self.llm_config is not None and self.llm_config.temperature is None:
            fallback = self.default_temperature
            if fallback is None:
                fallback = crew_temperature or self.get_crew_temperature(crew_id=crew_id)
            if fallback is not None:
                self.llm_config.temperature = fallback

        super().fill_with_defaults()

        if self.fcm_llm_config is not None and self.fcm_llm_config.temperature is None:
            self.fcm_llm_config.temperature = self.default_temperature

        return self

    def get_default_temperature(self) -> int:
        return self.default_temperature or DefaultAgentConfig.load().get_default_temperature()

    def get_rag_type_and_id(self) -> str | None:
        """
        Get assigned RAG type and ID in format "rag_type:id".
        """
        agent_naive_rag = self.agent_naive_rags.select_related("naive_rag").first()
        if agent_naive_rag:
            return f"naive:{agent_naive_rag.naive_rag.naive_rag_id}"

        agent_graph_rag = self.agent_graph_rags.select_related("graph_rag").first()
        if agent_graph_rag:
            return f"graph:{agent_graph_rag.graph_rag.graph_rag_id}"

        return None

    def get_rag_embedder_secret_id(self) -> int | None:
        """Get the assigned RAG embedder's Secret id, or None if there is none."""
        agent_naive_rag = self.agent_naive_rags.select_related("naive_rag__embedder").first()
        if agent_naive_rag:
            return self._embedder_secret_id(rag=agent_naive_rag.naive_rag)

        agent_graph_rag = self.agent_graph_rags.select_related("graph_rag__embedder").first()
        if agent_graph_rag:
            return self._embedder_secret_id(rag=agent_graph_rag.graph_rag)

        return None

    def get_rag_llm_secret_id(self) -> int | None:
        """Get the graph RAG LLM's Secret id, or None if there is none or for naive RAG."""
        agent_graph_rag = self.agent_graph_rags.select_related("graph_rag__llm").first()
        if agent_graph_rag:
            llm = agent_graph_rag.graph_rag.llm
            return llm.api_key_secret_id if llm else None
        return None

    @staticmethod
    def _embedder_secret_id(*, rag) -> int | None:
        """Get the RAG embedder's Secret id, tolerating both nullable hops."""
        embedder = rag.embedder
        return embedder.api_key_secret_id if embedder else None

    def __str__(self):
        return self.role


class AgentPythonCodeTools(SoftDeleteFields, models.Model):
    """
    DEPRECATED: AgentPythonCodeTools is deprecated. Use agents.AgentDefinition +
    AgentNode instead. Exists only for backward compatibility with existing
    Agent rows.
    """

    soft_delete_reference_fields = ("pythoncodetool",)

    agent = models.ForeignKey(
        "Agent",
        on_delete=models.CASCADE,
        related_name="python_code_tools",
    )
    pythoncodetool = models.ForeignKey("tools.PythonCodeTool", on_delete=models.CASCADE)

    class Meta:
        db_table = "tables_agent_python_code_tools_m2m"
        unique_together = ("agent_id", "pythoncodetool_id")
        default_manager_name = "objects"
        base_manager_name = "all_objects"
        constraints = [soft_delete_consistency_constraint()]


class AgentPythonCodeToolConfigs(SoftDeleteFields, models.Model):
    """
    DEPRECATED: AgentPythonCodeToolConfigs is deprecated. Use
    agents.AgentDefinition + AgentNode instead. Exists only for backward
    compatibility with existing Agent rows.
    """

    soft_delete_reference_fields = ("pythoncodetoolconfig",)

    agent = models.ForeignKey(
        "Agent", on_delete=models.CASCADE, related_name="python_code_tool_configs"
    )
    pythoncodetoolconfig = models.ForeignKey("tools.PythonCodeToolConfig", on_delete=models.CASCADE)

    class Meta:
        unique_together = (
            "agent_id",
            "pythoncodetoolconfig_id",
        )
        default_manager_name = "objects"
        base_manager_name = "all_objects"
        constraints = [soft_delete_consistency_constraint()]


class AgentMcpTools(models.Model):
    """
    DEPRECATED: AgentMcpTools is deprecated. Use agents.AgentDefinition +
    AgentNode instead. Exists only for backward compatibility with existing
    Agent rows.
    """

    agent = models.ForeignKey("Agent", on_delete=models.CASCADE, related_name="mcp_tools")
    mcptool = models.ForeignKey("tools.McpTool", on_delete=models.CASCADE)

    class Meta:
        db_table = "tables_agent_mcp_tools_m2m"
        unique_together = ("agent_id", "mcptool_id")


class Crew(OrgScopedModel, AbstractDefaultFillableModel):
    """
    DEPRECATED: Crew is deprecated. Use the new Agent/Task graph nodes
    (AgentNode, TaskNode) instead. New flows must not create Crew rows; this
    model exists only for backward compatibility with existing flows.
    """

    metadata = models.JSONField(default=dict)
    tags = models.ManyToManyField(to="CrewTag", blank=True, default=[])
    description = models.TextField(null=True, blank=True)
    name = models.TextField()
    agents = models.ManyToManyField(Agent, blank=True)
    process = models.CharField(max_length=255, choices=Process.choices, default=Process.SEQUENTIAL)
    memory = models.BooleanField(null=True, default=None)
    memory_llm_config = models.ForeignKey(
        "ai_models.LLMConfig",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        default=None,
        related_name="memory_llm_config",
    )
    embedding_config = models.ForeignKey(
        "ai_models.EmbeddingConfig",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        default=None,
    )
    manager_llm_config = models.ForeignKey(
        "ai_models.LLMConfig",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        default=None,
        related_name="manager_crews",
    )
    config = models.JSONField(null=True, blank=True)
    max_rpm = models.IntegerField(null=True, default=None)
    cache = models.BooleanField(null=True, default=None)
    full_output = models.BooleanField(default=False)
    planning = models.BooleanField(default=False)
    planning_llm_config = models.ForeignKey(
        "ai_models.LLMConfig",
        default=None,
        blank=True,
        null=True,
        on_delete=models.SET_NULL,
        related_name="planning_llm_config",
    )
    default_temperature = models.FloatField(null=True, default=None)

    def get_default_model(self):
        return DefaultCrewConfig.load()

    def fill_with_defaults(self):
        super().fill_with_defaults()
        self.default_temperature = self.get_default_temperature()

        if self.manager_llm_config is not None and self.manager_llm_config.temperature is None:
            self.manager_llm_config.temperature = self.default_temperature

        if self.planning_llm_config is not None and self.planning_llm_config.temperature is None:
            self.planning_llm_config.temperature = self.default_temperature

        return self

    def get_agents(self):
        agent_list: list[Agent] = []
        for agent in self.agents.all():
            agent: Agent

            agent_list.append(agent)
        return agent_list

    def get_default_temperature(self):
        if self.default_temperature is not None:
            return self.default_temperature
        return DefaultCrewConfig.load().default_temperature

    def __str__(self):
        return self.name


class TemplateAgent(models.Model):
    """
    DEPRECATED: TemplateAgent is deprecated. Use agents.AgentDefinition +
    AgentNode instead. Exists only for backward compatibility with existing
    templates.
    """

    role = models.TextField()
    goal = models.TextField()
    backstory = models.TextField()
    allow_delegation = models.BooleanField(default=False)
    memory = models.BooleanField(default=False)
    max_iter = models.IntegerField(default=25)

    llm_config = models.ForeignKey(
        "ai_models.LLMConfig",
        on_delete=models.SET_NULL,
        null=True,
        related_name="llm_template_agents",
        default=None,
    )
    fcm_llm_config = models.ForeignKey(
        "ai_models.LLMConfig",
        on_delete=models.SET_NULL,
        null=True,
        related_name="fcm_template_agents",
        default=None,
    )

    def __str__(self):
        return self.role


class Task(models.Model):
    """
    DEPRECATED: Task is deprecated. Use TaskNode/AgentNodeTask instead. New
    flows must not create Task rows; this model exists only for backward
    compatibility with existing crews.
    """

    crew = models.ForeignKey("Crew", on_delete=models.SET_NULL, null=True, default=None)
    name = models.TextField()
    agent = models.ForeignKey("Agent", on_delete=models.SET_NULL, null=True, default=None)
    instructions = models.TextField()
    knowledge_query = models.TextField(null=True, blank=True)
    expected_output = models.TextField()
    order = models.IntegerField(null=True, default=None)
    human_input = models.BooleanField(default=False)
    async_execution = models.BooleanField(default=False)
    config = models.JSONField(null=True, blank=True)
    output_model = models.JSONField(null=True, default=None)

    def __str__(self):
        return self.name


class TaskPythonCodeTools(SoftDeleteFields, models.Model):
    """
    DEPRECATED: TaskPythonCodeTools is deprecated. Use TaskNode/AgentNodeTask
    instead. Exists only for backward compatibility with existing Task rows.
    """

    soft_delete_reference_fields = ("tool",)

    task = models.ForeignKey(
        "Task", on_delete=models.CASCADE, related_name="task_python_code_tool_list"
    )
    tool = models.ForeignKey("tools.PythonCodeTool", on_delete=models.CASCADE)

    class Meta:
        unique_together = ("task", "tool")
        default_manager_name = "objects"
        base_manager_name = "all_objects"
        constraints = [soft_delete_consistency_constraint()]


class TaskPythonCodeToolConfigs(SoftDeleteFields, models.Model):
    """
    DEPRECATED: TaskPythonCodeToolConfigs is deprecated. Use TaskNode/AgentNodeTask
    instead. Exists only for backward compatibility with existing Task rows.
    """

    soft_delete_reference_fields = ("tool",)

    task = models.ForeignKey(
        "Task",
        on_delete=models.CASCADE,
        related_name="task_python_code_tool_config_list",
    )
    tool = models.ForeignKey("tools.PythonCodeToolConfig", on_delete=models.CASCADE)

    class Meta:
        unique_together = ("task", "tool")
        default_manager_name = "objects"
        base_manager_name = "all_objects"
        constraints = [soft_delete_consistency_constraint()]


class TaskMcpTools(models.Model):
    """
    DEPRECATED: TaskMcpTools is deprecated. Use TaskNode/AgentNodeTask instead.
    Exists only for backward compatibility with existing Task rows.
    """

    task = models.ForeignKey("Task", on_delete=models.CASCADE, related_name="task_mcp_tool_list")
    tool = models.ForeignKey("tools.McpTool", on_delete=models.CASCADE)

    class Meta:
        db_table = "tables_task_mcp_tools"
        unique_together = ("task", "tool")


class TaskContext(models.Model):
    """
    DEPRECATED: TaskContext is deprecated. Use AgentNodeTask.context_tasks
    instead. Exists only for backward compatibility with existing Task rows.
    """

    task = models.ForeignKey("Task", on_delete=models.CASCADE, related_name="task_context_list")
    context = models.ForeignKey("Task", on_delete=models.CASCADE, related_name="context_task_list")

    class Meta:
        unique_together = ("task", "context")
        constraints = [
            CheckConstraint(
                check=~models.Q(task=models.F("context")), name="task_not_equal_context"
            )
        ]

    def clean(self):
        super().clean()
        if (
            self.task.order is not None
            and self.context.order is not None
            and self.context.order >= self.task.order
        ):
            raise ValidationError("Context task order must be lower than the main task order")

        if self.task_id == self.context_id:
            raise ValidationError("A task cannot be assigned as its own context.")
