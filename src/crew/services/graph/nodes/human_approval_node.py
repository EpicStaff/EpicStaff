from datetime import UTC, datetime
from typing import Any

from langgraph.types import StreamWriter, interrupt
from loguru import logger
from models.state import State
from services.graph.events import StopEvent
from services.graph.exceptions import RefusedTemplatePlaceholderError
from services.graph.nodes.base_node import BaseNode
from src.shared.flow_templates import RefusedPlaceholderError, render_template
from src.shared.models import DecidedBy, Decision, HumanApprovalNodeData


class PendingResume:
    """Whether a resumed session still has to hand its decision to the paused node.

    A flow runs one path at a time, so the first Human approval node to run in a resumed
    session is the one that paused it. Every later run of a Human node is a new visit.
    """

    def __init__(self, pending: bool):
        self._pending = pending

    @property
    def pending(self) -> bool:
        return self._pending

    def take(self) -> bool:
        """Return whether the resume was pending, and mark it handed over."""
        pending, self._pending = self._pending, False
        return pending


class HumanApprovalNode(BaseNode):
    """Pause the session until a person decides, then route on the decision.

    The first run sends `approval_requested` and calls LangGraph `interrupt()`; crew then
    hands the checkpoint to Django. On resume LangGraph runs the node again and
    `interrupt()` returns the `Decision`, which becomes the node's output (see `_output`).

    A node without approvers does not pause: it outputs status `skipped` with no answer
    and takes the Approved route, or the Answered route of a Choices or Text form.
    """

    TYPE = "HUMAN_APPROVAL"
    LABEL = "Human approval node"

    def __init__(
        self,
        session_id: int,
        stop_event: StopEvent,
        node_data: HumanApprovalNodeData,
        pending_resume: PendingResume,
    ):
        super().__init__(
            session_id=session_id,
            node_name=node_data.node_name,
            stop_event=stop_event,
            input_map=node_data.input_map,
            output_variable_path=node_data.output_variable_path,
        )
        self.node_data = node_data
        self.pending_resume = pending_resume

    def resumes_from_interrupt(self) -> bool:
        return self.pending_resume.pending

    async def execute(self, state: State, writer: StreamWriter, execution_order: int, input_: Any):
        # The paused node still takes its decision when its approvers were removed meanwhile.
        if not self.node_data.has_approvers and not self.pending_resume.pending:
            return self._pass_without_approvers(state)
        message = self._render_message(input_)
        if not self.pending_resume.take():
            self.custom_session_message_writer.add_approval_requested_message(
                session_id=self.session_id,
                node_name=self.node_name,
                writer=writer,
                execution_order=execution_order,
                message=message,
                node_type=self.TYPE,
            )
        # Raises GraphInterrupt on the first run; returns the resume value on the second.
        decision = Decision.model_validate(
            interrupt({"message": message, "node_id": self.node_data.id})
        )
        self.custom_session_message_writer.add_approval_decided_message(
            session_id=self.session_id,
            node_name=self.node_name,
            writer=writer,
            execution_order=execution_order,
            decision=decision.decision,
            answer=decision.answer,
            decided_by_display=decision.decided_by_display,
            comment=decision.comment,
            other_option_selected=decision.other_option_selected,
            node_type=self.TYPE,
        )
        self._set_next_node(state, decision.decision)
        return self._output(decision)

    def _pass_without_approvers(self, state: State) -> dict:
        logger.info("Human approval node {} has no approvers; not pausing", self.node_name)
        outcome = "approved" if self.node_data.response_type == "boolean" else "answered"
        self._set_next_node(state, outcome)
        decision = Decision(
            decision=outcome,
            decided_by=DecidedBy(kind="system"),
            decided_by_display="System",
            decided_at=datetime.now(UTC),
        )
        return self._output(decision, skipped=True)

    def _output(self, decision: Decision, skipped: bool = False) -> dict:
        """Map the decision to the node's output.

        `status` is `answered` for any answer (approved, rejected or answered), `timeout`,
        or `skipped` when the node had no approvers. `type` is the node's form. Only an
        answer adds a value, under the key named like `type`. A Choices answer to a request
        that offered "Other" also adds `other_option_selected`, taken from the decision: the
        node may have been edited since the pause. Routing does not read this output.
        """
        response_type = self.node_data.response_type
        if skipped:
            status = "skipped"
        elif decision.decision == "timeout":
            status = "timeout"
        else:
            status = "answered"
        # Flow variables hold JSON values only; `decided_at` keeps its UTC offset form.
        output = {
            "status": status,
            "type": response_type,
            "decided_by": decision.decided_by.model_dump(mode="json"),
            "decided_by_display": decision.decided_by_display,
            "decided_at": decision.decided_at.isoformat(),
            "comment": decision.comment,
        }
        if status == "answered":
            output[response_type] = decision.answer
            if response_type == "choices" and decision.other_option_selected is not None:
                output["other_option_selected"] = decision.other_option_selected
        return output

    def _set_next_node(self, state: State, outcome: str) -> None:
        """Store the outcome's route as a runtime node name for the edge; None ends the flow."""
        routes = {
            "approved": self.node_data.approved_next_node,
            "rejected": self.node_data.rejected_next_node,
            "answered": self.node_data.answered_next_node,
            "timeout": self.node_data.timeout_next_node,
        }
        state["system_variables"].setdefault("nodes", {})[self.node_name] = {
            "result_node": routes[outcome]
        }

    def _render_message(self, input_: dict) -> str:
        try:
            rendered = render_template(self.node_data.message, input_)
        except RefusedPlaceholderError as error:
            raise RefusedTemplatePlaceholderError(str(error)) from error
        if rendered.unrendered_reason:
            logger.warning(
                "Approval message sent as written, no placeholder filled: {}",
                rendered.unrendered_reason,
            )
        for name in dict.fromkeys(rendered.missing):
            logger.warning("Approval message: no input value for placeholder {{{}}}", name)
        return rendered.text
