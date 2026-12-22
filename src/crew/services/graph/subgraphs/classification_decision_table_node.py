import itertools
import json
from typing import Any

from dotdict import DotDict
from foundation.cryptographer import AbstractCryptographer
from foundation.schemas import ErrorDetailSchema
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import StreamWriter
from loguru import logger
from pydantic import ValidationError
from services.graph.exceptions import InvalidStatePathError, PublicError
from services.graph.storage_credentials_picker import pick_storage_credentials
from services.litellm_failures import describe_litellm_failure
from services.run_python_code_service import RunPythonCodeService, raise_for_failed_run
from src.crew.models.graph_models import (
    GraphMessage,
)
from src.crew.models.state import State
from src.crew.services.graph.custom_message_writer import CustomSessionMessageWriter
from src.crew.services.graph.events import StopEvent
from src.crew.services.graph.session_audit_provider import emit_session_audit_event
from src.crew.services.secret_decryption import (
    SecretDecryptionError,
    decrypt_decision_config,
    decrypt_llm_data,
)
from src.shared.decision_models.adapter import DecisionModelError, evaluate
from src.shared.decision_models.json_llm import run_json_llm
from src.shared.flow_templates import RefusedPlaceholderError, render_template
from src.shared.llm_fallback_triggers import FALLBACK_TRIGGERS
from src.shared.models import PythonCodeData
from src.shared.models.ai_providers import LLMData
from src.shared.models.decision_models import DECISION_PROMPT_KIND, DECISION_QUESTIONS_ADAPTER
from src.shared.models.graph_nodes import (
    ClassificationConditionGroupData,
    ClassificationDecisionTableNodeData,
    PromptConfigData,
)
from src.shared.models.sessions import TokenUsage
from src.shared.models.storage_scope import StorageCredentials
from src.shared.sandbox_answers import sandbox_failure
from src.shared.sandbox_errors import SANDBOX_SERVER_ERROR_MESSAGE
from src.shared.spend import SpendLimitReached, TokenBudgetReached
from src.shared.state_path import split_state_path_segments
from utils.map_variables import MISSING, split_default, to_plain_data, walk_state_path
from utils.set_output_variables import set_output_variables
from utils.state_path import split_dynamic_key_path, split_state_path

# Expressions arrive as data and are compiled one at a time, so a syntax error in a
# row after the match never surfaces. Each row gets a fresh variable namespace;
# builtins, sys.modules and imported modules are shared by all rows of a batch.
# Lookup order matches the old per-row code, where the expression sat inside main():
# `variables`, then the identifier-named variables, then the sandbox module globals
# (json, os, sys, DotDict, get_secret, ...). A result that isn't a boolean stops the
# batch with `not_boolean`, so crew states it without reading an error text.
_EVALUATE_UNTIL_MATCH_CODE = """
import traceback
import types


def _to_ns(obj):
    if isinstance(obj, dict):
        return types.SimpleNamespace(**{k: _to_ns(v) for k, v in obj.items()})
    if isinstance(obj, list):
        return [_to_ns(i) for i in obj]
    return obj


def _build_namespace(raw_variables):
    namespace = dict(globals())
    for key, value in raw_variables.items():
        if key.isidentifier():
            namespace[key] = _to_ns(value)
    namespace["variables"] = _to_ns(raw_variables)
    return namespace


def main(expressions, variables):
    results = []
    for expression in expressions:
        try:
            result = eval(
                compile(expression, "<condition>", "eval"), _build_namespace(variables)
            )
        # BaseException so that exit() in an expression is reported against its row.
        except BaseException as error:
            message = "".join(traceback.format_exception_only(type(error), error)).strip()
            return {"results": results, "error": message, "not_boolean": False}
        if not isinstance(result, bool):
            return {"results": results, "error": None, "not_boolean": True}
        results.append(result)
        if result:
            break
    return {"results": results, "error": None, "not_boolean": False}
"""


class ClassificationDecisionTableNodeError(PublicError):
    """Custom exception for errors related to ClassificationDecisionTableNode."""

    code = "classification_decision_table_failed"


def _raise_for_failed_run(result: dict, subject: str) -> None:
    raise_for_failed_run(
        result, sandbox_failure(result), ClassificationDecisionTableNodeError, subject=subject
    )


def _llm_config_record(config_id: int | None, llm: LLMData) -> dict:
    """Name the LLM config of a prompt message, as the session view shows it."""
    return {"id": config_id, "config_name": llm.config.custom_name, "model": llm.config.model}


def _prompt_llm_failure(
    prompt_id: str, error: BaseException, model_name: str
) -> tuple[str, str] | None:
    """Return the message and code of a prompt whose LLM call raised `error`.

    None when `error` isn't an LLM failure (a bug, a parse error): the caller re-raises it,
    so the row loop logs it and shows the node's fixed fact.
    """
    fact = describe_litellm_failure(error, model_name)
    if fact is None:
        return None
    return f'Prompt "{prompt_id}": {fact.detail}', fact.code


def _read_state_path(roots: DotDict, path: str) -> Any:
    """Read `path` from `roots` with the regular input map grammar, plus dynamic keys.

    A dynamic key (`messages[variables.index]`) is read as a path first, and its value is
    then used as the key or index. Nested dynamic keys are not supported.

    Returns:
        The value as plain data, or MISSING when a named segment is absent, the dynamic
        key's own path included, or when a dynamic key is not a key of the mapping it reads.

    Raises:
        InvalidStatePathError: A segment starts with `_`, dynamic key paths included, a
            bracket holds something other than a list index or one variable path, or the
            path reads something other than plain data.
        LookupError, TypeError: A list index, written or read from a dynamic key, is not in
            the value it reads.
    """
    fragments = split_dynamic_key_path(path)
    value = walk_state_path(roots, split_state_path_segments(fragments[0]))
    for key_path, fragment in zip(fragments[1::2], fragments[2::2], strict=True):
        if value is MISSING:
            return MISSING
        key = _read_state_path(roots, key_path)
        # A key absent from a mapping is a missing name, so a default covers it, as it
        # covers the first message of a chat that has no entry yet.
        if key is MISSING or (isinstance(value, dict) and key not in value):
            return MISSING
        value = walk_state_path(value[key], split_state_path_segments(fragment))
    return MISSING if value is MISSING else to_plain_data(value, path)


class ClassificationDecisionTableNodeSubgraph:
    TYPE = "CLASSIFICATION_DECISION_TABLE"

    def __init__(
        self,
        session_id: int,
        node_data: ClassificationDecisionTableNodeData,
        graph_builder: StateGraph,
        stop_event: StopEvent,
        secrets_cryptographer: AbstractCryptographer,
        redis_service=None,
        custom_session_message_writer: CustomSessionMessageWriter | None = None,
        storage_credentials: StorageCredentials | None = None,
        storage_credentials_by_grant: dict[str, StorageCredentials] | None = None,
        graph_id: int | None = None,
        org_id: int | None = None,
        token_budget: int | None = None,
    ):
        self.node_data = node_data
        self._graph_builder = graph_builder
        self.session_id = session_id
        self.node_name = node_data.node_name
        self.stop_event = stop_event
        self.secrets_cryptographer = secrets_cryptographer
        self.redis_service = redis_service
        self.custom_session_message_writer = (
            custom_session_message_writer or CustomSessionMessageWriter()
        )
        self.storage_credentials = storage_credentials
        self.storage_credentials_by_grant = storage_credentials_by_grant or {}
        self.graph_id = graph_id
        self.org_id = org_id
        self.token_budget = token_budget

    def _spend_scope(self) -> dict:
        """The spend ledger arguments of this node's LLM calls.

        Without an organisation only the session's token budget is checked; a node built
        without a Redis service checks and records nothing.
        """
        if self.redis_service is None:
            return {}
        return {
            "redis": self.redis_service.aioredis_client,
            "org_id": self.org_id,
            "session_id": self.session_id,
            "token_budget": self.token_budget,
        }

    async def _publish_message(self, graph_message: GraphMessage):
        """Add a GraphMessage directly to the graph message stream.
        Subgraph StreamWriter messages don't propagate to the parent graph's
        astream, so we write to Redis directly instead - and, since that
        also means _emit_session_audit_event's own interception point (the
        parent's astream loop) never sees these chunks either, dispatch to
        the audit pipeline explicitly here too, right alongside the primary
        write (the same encoded message, so both pipelines agree on the
        event's identity and content)."""
        if self.redis_service is None:
            return
        data = graph_message.to_payload()
        encoded_data = GraphMessage.encode_payload(data)
        await self.redis_service.aadd_graph_message(data["uuid"], encoded_data)
        try:
            emit_session_audit_event(encoded_data)
        except Exception as audit_exc:
            # Audit must never break the primary pipeline.
            logger.warning(f"Audit dispatch failed, dropping: {audit_exc}")

    def _resolve_input_map(
        self, input_map: dict[str, str] | None, state: State, label: str
    ) -> dict:
        """Resolve an input map against state like a regular node's, `path|default` included.

        Unlike a regular node, a path that is not found and has no default fails the table
        instead of passing None. A path may start at `variables`, `system_variables`,
        `session_id` or `node_name`, and may hold dynamic keys (see `_read_state_path`).

        Args:
            label: Names the map in the error, such as "Pre-computation".

        Raises:
            ClassificationDecisionTableNodeError: A path cannot be read; the message names
                the entry and its path, never a value.
        """
        if not input_map:
            return {}

        roots = DotDict(
            {
                "variables": state["variables"],
                "system_variables": state.get("system_variables", {}),
                "session_id": self.session_id,
                "node_name": self.node_name,
            }
        )
        resolved: dict = {}
        for name, mapped_path in input_map.items():
            entry = f"{label} input map entry '{name}'"
            path, has_default, default = split_default(mapped_path)
            # An unfilled editor row arrives as ''. With no segment the walk would return
            # every root, so the whole state would go to the sandbox or decision model provider.
            if not split_state_path_segments(path):
                raise ClassificationDecisionTableNodeError(f"{entry} has no variable path.")
            try:
                value = _read_state_path(roots, path)
            except InvalidStatePathError as error:
                raise ClassificationDecisionTableNodeError(f"{entry}: {error}") from error
            except (LookupError, TypeError):
                raise ClassificationDecisionTableNodeError(
                    f"{entry}: variable path '{path}' reads a list index that its value "
                    "does not have."
                ) from None
            if value is MISSING:
                if not has_default:
                    raise ClassificationDecisionTableNodeError(
                        f"{entry}: variable path '{path}' was not found and has no default "
                        f"(write '{path}|null' to allow a missing value)."
                    )
                value = default
            resolved[name] = value
        return resolved

    async def _execute_computation(
        self,
        python_code: "PythonCodeData | None",
        input_map: dict[str, str] | None,
        output_variable_path: str | None,
        state: State,
        label: str,
    ) -> None:
        """Execute computation via sandboxed RunPythonCodeService."""
        if python_code is None or not python_code.code.strip():
            return

        # Rejected before the sandbox call, which would otherwise run for nothing.
        if output_variable_path:
            split_state_path(output_variable_path)

        inputs = self._resolve_input_map(input_map, state, label)

        result = await RunPythonCodeService(redis_service=self.redis_service).run_code(
            python_code_data=python_code,
            inputs=inputs,
            stop_event=self.stop_event,
            # Each code slot runs with the account of its own grant.
            storage_credentials=pick_storage_credentials(
                python_code.storage_grant,
                self.graph_id,
                self.storage_credentials,
                self.storage_credentials_by_grant,
            ),
        )

        _raise_for_failed_run(result, f"{label} code")

        if output_variable_path:
            output = json.loads(result["result_data"])
            set_output_variables(
                state=state,
                output_variable_path=output_variable_path,
                output=output,
            )

    async def _execute_pre_computation(self, state: State) -> None:
        """Execute pre-computation via sandbox."""
        await self._execute_computation(
            python_code=self.node_data.pre_python_code,
            input_map=self.node_data.pre_input_map,
            output_variable_path=self.node_data.pre_output_variable_path,
            state=state,
            label="Pre-computation",
        )

    async def _execute_post_computation(self, state: State) -> None:
        """Execute post-computation via sandbox."""
        await self._execute_computation(
            python_code=self.node_data.post_python_code,
            input_map=self.node_data.post_input_map,
            output_variable_path=self.node_data.post_output_variable_path,
            state=state,
            label="Post-computation",
        )

    def _build_var_assignments(self, variable_keys: list[str]) -> str:
        """Generate explicit local variable assignments from state keys."""
        lines = []
        for key in variable_keys:
            if key.isidentifier():
                lines.append(f"    {key} = _to_ns(_raw.get('{key}'))")
        return "\n".join(lines)

    @staticmethod
    def _build_condition_expression(group: ClassificationConditionGroupData) -> str | None:
        """Combine a row's field_expressions and main expression into one expression.

        Field expression format:
          - Bare value: auto-wrapped as `field == value` (value must be valid Python,
            e.g. `"start"`, `True`, `42`)
          - Operator prefix: `> 5`, `!= "end"`, `in ("a", "b")` → prepended with field name
          - Full expression with operators: used as-is (e.g. `field > 0 and field < 10`)
        """
        parts = []
        _operator_prefixes = (
            "==",
            "!=",
            ">=",
            "<=",
            ">",
            "<",
            " in ",
            " not ",
        )
        if group.field_expressions:
            for field_name, field_expr in group.field_expressions.items():
                if field_expr and field_expr.strip():
                    expr = field_expr.strip()
                    if expr.startswith(_operator_prefixes) or expr.startswith(
                        ("in ", "not ", "is ")
                    ):
                        expr = f"{field_name} {expr}"
                    elif not any(
                        op in expr
                        for op in (
                            "==",
                            "!=",
                            ">=",
                            "<=",
                            ">",
                            "<",
                            " in ",
                            " not ",
                            " is ",
                            " and ",
                            " or ",
                        )
                    ):
                        expr = f"{field_name} == {expr}"
                    parts.append(f"({expr})")
        if group.expression and group.expression.strip():
            parts.append(f"({group.expression.strip()})")

        return " and ".join(parts) if parts else None

    async def _evaluate_until_match(
        self, expressions: list[str], state: State, scope: str
    ) -> tuple[list[bool], str | None, bool]:
        """Evaluate row expressions in order, in one sandbox run, up to the first match.

        Only a matched row changes state, so every row up to the next match sees the
        same variables and can share one run. Evaluation stops at the first True or the
        first failing or non-boolean expression; later expressions are never compiled or
        run. The whole batch shares one SANDBOX_DEFAULT_EXECUTION_TIMEOUT.

        Args:
            scope: Names the rows of this run in a failure message, e.g. `Condition "A"`.

        Returns:
            The result of each evaluated row; the error message of the row right after
            them (index `len(results)`) if that row failed, else None; and whether that
            row gave something other than a boolean.

        Raises:
            ClassificationDecisionTableNodeError: The sandbox run itself failed or
                returned an unreadable result.
        """
        result = await RunPythonCodeService(redis_service=self.redis_service).run_code(
            python_code_data=PythonCodeData(
                code=_EVALUATE_UNTIL_MATCH_CODE,
                entrypoint="main",
                org_id=self.org_id,
            ),
            inputs={
                "expressions": expressions,
                "variables": state["variables"].model_dump(),
            },
            stop_event=self.stop_event,
            storage_credentials=self.storage_credentials,
        )

        _raise_for_failed_run(result, scope)
        try:
            evaluation = json.loads(result["result_data"])
            return evaluation["results"], evaluation["error"], evaluation["not_boolean"]
        except (TypeError, ValueError, KeyError) as error:
            self._log_unreadable_result(result["result_data"], error)
            raise ClassificationDecisionTableNodeError(
                f"{scope}: {SANDBOX_SERVER_ERROR_MESSAGE}"
            ) from error

    def _log_unreadable_result(self, result_data: Any, error: Exception) -> None:
        logger.opt(exception=error).error(
            "Classification decision table '{}' got an unreadable code result {!r} (session_id={})",
            self.node_name,
            result_data,
            self.session_id,
        )

    async def _execute_manipulation(self, manipulation: str, state: State, group_name: str) -> None:
        """Execute manipulation code in sandbox. Updates state variables."""
        variables_dict = state["variables"].model_dump()

        var_assignments = self._build_var_assignments(list(variables_dict.keys()))

        code = f"""
import types

def _to_ns(obj):
    if isinstance(obj, dict):
        return types.SimpleNamespace(**{{k: _to_ns(v) for k, v in obj.items()}})
    if isinstance(obj, list):
        return [_to_ns(i) for i in obj]
    return obj

def _from_ns(obj):
    if isinstance(obj, types.SimpleNamespace):
        return {{k: _from_ns(v) for k, v in vars(obj).items()}}
    if isinstance(obj, list):
        return [_from_ns(i) for i in obj]
    return obj

def main(**kwargs) -> dict:
    _raw = kwargs.get("variables", {{}})
{var_assignments}
    variables = _to_ns(_raw)

{self._indent_code(manipulation)}

    # Write back from namespace to dict
    return _from_ns(variables)
"""
        python_code_data = PythonCodeData(
            code=code,
            entrypoint="main",
            org_id=self.org_id,
        )

        variables_dict = state["variables"].model_dump()

        result = await RunPythonCodeService(redis_service=self.redis_service).run_code(
            python_code_data=python_code_data,
            inputs={"variables": variables_dict},
            stop_event=self.stop_event,
            storage_credentials=self.storage_credentials,
        )

        _raise_for_failed_run(result, f'Condition "{group_name}"')

        try:
            variables = json.loads(result["result_data"])
        except (TypeError, ValueError) as error:
            self._log_unreadable_result(result["result_data"], error)
            raise ClassificationDecisionTableNodeError(
                f'Condition "{group_name}": {SANDBOX_SERVER_ERROR_MESSAGE}'
            ) from error
        state["variables"].update(variables)

    def _render_prompt(self, prompt_id: str, prompt_text: str, variables: dict) -> str:
        """Fill `{var_name}` and data-path placeholders (`{a.b}`, `{a[0]}`) from `variables`.

        The prompt is sent as written, nothing filled, when a placeholder names a missing
        variable, key or index, or when `render_template` leaves the whole template unrendered.

        Raises:
            ClassificationDecisionTableNodeError: The prompt holds a refused placeholder.
        """
        try:
            rendered = render_template(prompt_text, variables)
        except RefusedPlaceholderError as error:
            raise ClassificationDecisionTableNodeError(f'Prompt "{prompt_id}": {error}') from error
        if rendered.unrendered_reason:
            logger.warning(
                "Classification node '{}' prompt sent as written, no placeholder filled: {}",
                self.node_name,
                rendered.unrendered_reason,
            )
        if rendered.missing:
            return prompt_text
        return rendered.text

    def _store_prompt_result(
        self, prompt_config: PromptConfigData, result: Any, state: State
    ) -> str:
        """Store a prompt result under its result variable and apply variable_mappings.

        Returns the result variable name.
        """
        result_var = prompt_config.result_variable or "prompt_result"
        state["variables"].update({result_var: result})

        # Apply variable_mappings: extract specific fields from result into state variables
        if prompt_config.variable_mappings and isinstance(result, dict):
            for state_var, result_field in prompt_config.variable_mappings.items():
                if result_field in result:
                    state["variables"].update({state_var: result[result_field]})
                    logger.debug("Mapped result.{} -> variables.{}", result_field, state_var)
        return result_var

    async def _execute_decision_model_prompt(
        self, prompt_id: str, prompt_config: PromptConfigData, state: State
    ) -> dict:
        """Run a decision model entry and store its answers under the result variable.

        Every failure is raised as ClassificationDecisionTableNodeError with our own
        wording, so provider and validation text never reaches the session messages.
        A spend-ledger refusal (TokenBudgetReached, SpendLimitReached) propagates unwrapped
        and stops the session, as on the LLM prompt path.
        """
        config = prompt_config.decision_config
        if config is None:
            raise ClassificationDecisionTableNodeError(
                f'Prompt "{prompt_id}" has no decision model config.'
            )

        try:
            questions = DECISION_QUESTIONS_ADAPTER.validate_python(prompt_config.questions)
        except ValidationError:
            raise ClassificationDecisionTableNodeError(
                f'Prompt "{prompt_id}" has no valid decision model questions.'
            ) from None

        state_sent = self._resolve_input_map(
            prompt_config.input_map, state, f"Prompt '{prompt_id}'"
        )
        if all(value is None for value in state_sent.values()):
            raise ClassificationDecisionTableNodeError(f'Prompt "{prompt_id}" has no input values.')

        try:
            decrypted_config = decrypt_decision_config(config, self.secrets_cryptographer)
        except SecretDecryptionError as error:
            raise ClassificationDecisionTableNodeError(f'Prompt "{prompt_id}": {error}') from None

        try:
            result, usage = await evaluate(
                decrypted_config, state_sent, questions, **self._spend_scope()
            )
        except DecisionModelError as error:
            logger.opt(exception=error).error(
                "Decision model call failed for prompt '{}' in node '{}'", prompt_id, self.node_name
            )
            raise ClassificationDecisionTableNodeError(f'Prompt "{prompt_id}": {error}') from error

        stored = result.model_dump(mode="json")
        result_var = self._store_prompt_result(prompt_config, stored, state)

        return {
            "prompt_text": json.dumps(state_sent, indent=2),
            "raw_response": json.dumps(stored),
            "parsed_result": stored,
            "result_variable": result_var,
            "usage": usage.model_dump(),
            "provider": result.provider,
            "model_version": result.model_version,
        }

    async def _execute_prompt(self, prompt_id: str, state: State) -> dict:
        """Execute an LLM prompt referenced by ID. Stores result in variables.
        Returns dict with prompt_text, raw_response, parsed_result, result_variable, usage."""
        prompt_config: PromptConfigData | None = self.node_data.prompts.get(prompt_id)
        if prompt_config is None:
            logger.warning(f"Prompt ID '{prompt_id}' not found in prompt library, skipping.")
            return {}

        if prompt_config.kind == DECISION_PROMPT_KIND:
            return await self._execute_decision_model_prompt(prompt_id, prompt_config, state)

        llm_data = prompt_config.llm_data
        if llm_data is None:
            raise ClassificationDecisionTableNodeError(f'Prompt "{prompt_id}" has no LLM.')

        # Render prompt with current variables
        # Plain data: the prompt is the flow author's text and must not reach live DotDict objects.
        variables_dict = state["variables"].deep_dump()
        rendered_prompt = self._render_prompt(prompt_id, prompt_config.prompt_text, variables_dict)

        logger.debug(
            "Executing prompt '{}', result_variable='{}'",
            prompt_id,
            prompt_config.result_variable,
        )

        try:
            decrypted_llm_data = decrypt_llm_data(llm_data, self.secrets_cryptographer)
        except SecretDecryptionError as error:
            raise ClassificationDecisionTableNodeError(f'Prompt "{prompt_id}": {error}') from None

        answered_llm_config = _llm_config_record(prompt_config.llm_id, llm_data)
        fallback_record = None
        # A primary call failing with a fallback trigger switches straight to the fallback,
        # once; neither config is retried.
        try:
            result, usage = await run_json_llm(
                prompt=rendered_prompt,
                llm=decrypted_llm_data,
                output_schema=prompt_config.output_schema,
                **self._spend_scope(),
            )
        except (TokenBudgetReached, SpendLimitReached):
            # A refused call stops the session; it is not this node's error.
            raise
        except FALLBACK_TRIGGERS as primary_error:
            result, usage = await self._run_prompt_on_fallback(
                prompt_id, prompt_config, rendered_prompt, primary_error
            )
            fallback_record = {
                "primary": answered_llm_config,
                "error_type": type(primary_error).__name__,
            }
            answered_llm_config = _llm_config_record(
                self.node_data.fallback_llm_config_id, self.node_data.fallback_llm
            )
        # The provider's message can quote the API key or the endpoint: it is only logged.
        except Exception as e:
            fact = describe_litellm_failure(e, llm_data.config.model)
            # Not an LLM failure (a bug, a parse error): the row loop logs it and shows
            # the node's generic fact.
            if fact is None:
                raise
            logger.opt(exception=e).error(
                "LLM call failed for prompt '{}' in node '{}'", prompt_id, self.node_name
            )
            raise ClassificationDecisionTableNodeError(
                f'Prompt "{prompt_id}": {fact.detail}', code=fact.code
            ) from e

        # Capture raw response text before JSON parsing
        raw_response = str(result) if not isinstance(result, str) else result

        logger.debug(
            "Prompt '{}' completed. Tokens: {}, Result type: {}",
            prompt_id,
            usage.total_tokens,
            type(result).__name__,
        )

        result_var = self._store_prompt_result(prompt_config, result, state)

        return {
            "prompt_text": rendered_prompt,
            "raw_response": raw_response,
            "parsed_result": result,
            "result_variable": result_var,
            "usage": usage.model_dump(),
            "llm_config": answered_llm_config,
            "fallback": fallback_record,
        }

    async def _run_prompt_on_fallback(
        self,
        prompt_id: str,
        prompt_config: PromptConfigData,
        rendered_prompt: str,
        primary_error: BaseException,
    ) -> tuple[Any, TokenUsage]:
        """Answer the prompt once on the node's fallback LLM after its primary hit `primary_error`.

        A failed LLM call reads as its `describe_litellm_failure` fact and code: the
        primary's when there is no usable fallback, the fallback's when it failed too.
        A fallback key that doesn't decrypt reads as that error after the prompt, as a
        primary key does. Any other failure of the fallback call is re-raised, so the row
        loop shows the node's fixed fact. The provider's own text may quote request
        details, so it is only logged.

        Raises:
            ClassificationDecisionTableNodeError: The node has no usable fallback, the
                fallback is the prompt's own config, its key doesn't decrypt, or the
                fallback call failed too.
        """
        fallback_llm = self.node_data.fallback_llm
        if fallback_llm is None or prompt_config.llm_id == self.node_data.fallback_llm_config_id:
            failure = _prompt_llm_failure(
                prompt_id, primary_error, prompt_config.llm_data.config.model
            )
            if failure is None:
                raise primary_error
            logger.opt(exception=primary_error).error(
                "LLM call failed for prompt '{}' in node '{}'", prompt_id, self.node_name
            )
            message, code = failure
            if self.node_data.fallback_llm_warning:
                message = f"{message} {self.node_data.fallback_llm_warning}"
            raise ClassificationDecisionTableNodeError(message, code=code) from primary_error

        primary_name = prompt_config.llm_data.config.custom_name
        fallback_name = fallback_llm.config.custom_name
        logger.opt(exception=primary_error).warning(
            "LLM call failed for prompt '{}' in node '{}' on \"{}\"; retrying on fallback \"{}\"",
            prompt_id,
            self.node_name,
            primary_name,
            fallback_name,
        )
        try:
            decrypted_fallback_llm = decrypt_llm_data(fallback_llm, self.secrets_cryptographer)
        except SecretDecryptionError as error:
            raise ClassificationDecisionTableNodeError(f'Prompt "{prompt_id}": {error}') from None
        try:
            return await run_json_llm(
                prompt=rendered_prompt,
                llm=decrypted_fallback_llm,
                output_schema=prompt_config.output_schema,
                **self._spend_scope(),
            )
        except (TokenBudgetReached, SpendLimitReached):
            raise
        except Exception as fallback_error:
            failure = _prompt_llm_failure(prompt_id, fallback_error, fallback_llm.config.model)
            if failure is None:
                raise
            logger.opt(exception=fallback_error).error(
                "Fallback LLM call failed for prompt '{}' in node '{}'", prompt_id, self.node_name
            )
            message, code = failure
            raise ClassificationDecisionTableNodeError(message, code=code) from fallback_error

    def _indent_code(self, code: str) -> str:
        """Indent code block by 4 spaces for wrapping inside a function."""
        lines = code.split("\n")
        return "\n".join("    " + line for line in lines)

    def execution_order(self, state: State):
        return state["system_variables"]["nodes"][self.node_name]["execution_order"]

    def build(self) -> CompiledStateGraph:
        """Build the classification decision table subgraph."""

        enter_node = self.node_data.node_name
        evaluate_node = self.node_data.node_name + "_evaluate"

        # Sort condition groups by order, excluding disabled (dock_visible=False) groups
        enabled_groups = [g for g in self.node_data.condition_groups if g.dock_visible]
        skipped = [g.group_name for g in self.node_data.condition_groups if not g.dock_visible]
        if skipped:
            logger.debug(
                "Skipping disabled condition groups in '{}': {}",
                self.node_data.node_name,
                skipped,
            )
        sorted_groups = sorted(
            enabled_groups,
            key=lambda g: g.order,
        )
        condition_expressions = [self._build_condition_expression(g) for g in sorted_groups]

        async def enter_node_function(state: State, writer: StreamWriter):
            logger.debug("Entering classification decision table: {}", self.node_name)
            if self.node_data.fallback_llm_warning:
                logger.warning(
                    "Classification decision table '{}': {}",
                    self.node_name,
                    self.node_data.fallback_llm_warning,
                )

            update_variables = {
                "result_node": None,
                "default_node": self.node_data.default_next_node,
            }
            if state["system_variables"].get("nodes") is None:
                state["system_variables"]["nodes"] = {}

            order = state["system_variables"].get("execution_order", 0)
            state["system_variables"]["execution_order"] = order + 1

            if state["system_variables"]["nodes"].get(self.node_name) is None:
                state["system_variables"]["nodes"][self.node_name] = update_variables
            else:
                state["system_variables"]["nodes"][self.node_name].update(update_variables)
            state["system_variables"]["nodes"][self.node_name]["execution_order"] = order

            input_vars = state["variables"].model_dump()
            msg = self.custom_session_message_writer.add_start_message(
                session_id=self.session_id,
                node_name=self.node_name,
                writer=writer,
                input_=input_vars,
                execution_order=self.execution_order(state),
                node_type=self.TYPE,
            )
            await self._publish_message(msg)

            # Execute pre-computation
            try:
                await self._execute_pre_computation(state)
            except (ClassificationDecisionTableNodeError, InvalidStatePathError) as e:
                logger.error(f"Pre-computation error: {e}")
                state["system_variables"]["nodes"][self.node_name]["result_node"] = (
                    self.node_data.next_error_node or END
                )
                msg = self.custom_session_message_writer.add_error_message(
                    session_id=self.session_id,
                    node_name=self.node_name,
                    writer=writer,
                    execution_order=self.execution_order(state),
                    node_type=self.TYPE,
                    public_error=ErrorDetailSchema(code=e.code, detail=str(e)),
                )
                await self._publish_message(msg)
                return state

            return state

        async def route_to_error_node(
            state: State,
            writer: StreamWriter,
            public_error: ErrorDetailSchema | None,
            error: Exception | None = None,
        ):
            """Route to the error node and publish error, then finish.

            The finish closes the CDT message group in the UI, as on the
            pre-computation error path. With `public_error`, the caller has
            already logged the raw error and that item is the only one that
            reaches the client. Without it, the message writer logs `error` and
            streams its fixed `Node "<name>" failed.` fact."""
            decision_vars = state["system_variables"]["nodes"][self.node_name]
            decision_vars["result_node"] = self.node_data.next_error_node or END
            msg = self.custom_session_message_writer.add_error_message(
                session_id=self.session_id,
                node_name=self.node_name,
                writer=writer,
                execution_order=self.execution_order(state),
                node_type=self.TYPE,
                error=error,
                public_error=public_error,
            )
            await self._publish_message(msg)
            msg = self.custom_session_message_writer.add_finish_message(
                session_id=self.session_id,
                node_name=self.node_name,
                writer=writer,
                output=decision_vars["result_node"],
                execution_order=self.execution_order(state),
                state=state,
                node_type=self.TYPE,
            )
            await self._publish_message(msg)
            return state

        async def evaluate_node_function(state: State, writer: StreamWriter):
            """Evaluate all condition groups top-to-bottom with continue/stop logic."""
            logger.debug("Evaluating classification decision table: {}", self.node_name)

            decision_vars = state["system_variables"]["nodes"][self.node_name]

            # If result already set (e.g., pre-computation error), skip
            if decision_vars["result_node"] is not None:
                msg = self.custom_session_message_writer.add_finish_message(
                    session_id=self.session_id,
                    node_name=self.node_name,
                    writer=writer,
                    output=decision_vars["result_node"],
                    execution_order=self.execution_order(state),
                    state=state,
                    node_type=self.TYPE,
                )
                await self._publish_message(msg)
                return state

            matched_next_node = None
            matched_condition_name = None
            # The dropped-fallback warning concerns the whole node run, so only its first
            # LLM prompt message carries it.
            pending_fallback_warning = self.node_data.fallback_llm_warning

            group_index = 0
            while group_index < len(sorted_groups):
                group = sorted_groups[group_index]
                # Step 1: Evaluate the run of expression rows from here up to the
                # next match in one sandbox call. A row without an expression
                # matches without one.
                batch_expressions = list(
                    itertools.takewhile(bool, condition_expressions[group_index:])
                )
                # A failure of the batch run itself belongs to no single row.
                batch_scope = f'Condition "{group.group_name}"'
                if len(batch_expressions) > 1:
                    last_group = sorted_groups[group_index + len(batch_expressions) - 1]
                    batch_scope = f'Conditions "{group.group_name}" to "{last_group.group_name}"'
                try:
                    if batch_expressions:
                        (
                            results,
                            expression_error,
                            not_boolean,
                        ) = await self._evaluate_until_match(batch_expressions, state, batch_scope)
                    else:
                        results, expression_error, not_boolean = [True], None, False

                    for expression_result in results:
                        group = sorted_groups[group_index]
                        msg = self.custom_session_message_writer.add_condition_group_message(
                            session_id=self.session_id,
                            node_name=self.node_name,
                            group_name=group.group_name,
                            result=expression_result,
                            writer=writer,
                            execution_order=self.execution_order(state),
                            expression=group.expression,
                        )
                        await self._publish_message(msg)
                        group_index += 1

                    if expression_error is not None:
                        group = sorted_groups[group_index]
                        raise ClassificationDecisionTableNodeError(
                            f'Condition "{group.group_name}": {expression_error}'
                        )
                    if not_boolean:
                        group = sorted_groups[group_index]
                        raise ClassificationDecisionTableNodeError(
                            f'Condition "{group.group_name}" didn\'t give true or false.'
                        )

                    if not results[-1]:
                        continue

                    logger.debug("Condition '{}' matched.", group.group_name)
                    matched_condition_name = group.group_name

                    # Step 2: Execute prompt (if prompt_id is set)
                    if group.prompt_id:
                        prompt_result = await self._execute_prompt(group.prompt_id, state)
                        if prompt_result:
                            fallback_warning = None
                            prompt_kind = self.node_data.prompts[group.prompt_id].kind
                            if prompt_kind != DECISION_PROMPT_KIND:
                                fallback_warning = pending_fallback_warning
                                pending_fallback_warning = None
                            msg = self.custom_session_message_writer.add_classification_prompt_message(
                                session_id=self.session_id,
                                node_name=self.node_name,
                                writer=writer,
                                execution_order=self.execution_order(state),
                                prompt_id=group.prompt_id,
                                prompt_text=prompt_result.get("prompt_text", ""),
                                raw_response=prompt_result.get("raw_response", ""),
                                parsed_result=prompt_result.get("parsed_result"),
                                result_variable=prompt_result.get("result_variable", ""),
                                usage=prompt_result.get("usage", {}),
                                provider=prompt_result.get("provider"),
                                model_version=prompt_result.get("model_version"),
                                llm_config=prompt_result.get("llm_config"),
                                fallback=prompt_result.get("fallback"),
                                fallback_warning=fallback_warning,
                            )
                            await self._publish_message(msg)

                    # Step 3: Execute manipulation (field_manipulations + main manipulation)
                    manip_parts = []
                    if group.field_manipulations:
                        for var_name, var_expr in group.field_manipulations.items():
                            if var_expr and var_expr.strip():
                                target = var_name.strip()
                                if not target.startswith("variables."):
                                    target = f"variables.{target}"
                                manip_parts.append(f"{target} = {var_expr.strip()}")
                    if group.manipulation:
                        manip_parts.append(group.manipulation)
                    combined_manipulation = "\n".join(manip_parts) if manip_parts else None

                    if combined_manipulation:
                        vars_before = state["variables"].model_dump()
                        await self._execute_manipulation(
                            combined_manipulation, state, group.group_name
                        )
                        vars_after = state["variables"].model_dump()
                        changed = {k: v for k, v in vars_after.items() if vars_before.get(k) != v}
                        msg = self.custom_session_message_writer.add_condition_group_manipulation_message(
                            session_id=self.session_id,
                            node_name=self.node_name,
                            group_name=group.group_name,
                            state=state,
                            writer=writer,
                            execution_order=self.execution_order(state),
                            changed_variables=changed,
                        )
                        await self._publish_message(msg)

                    # Step 4: An explicit route is terminal — take it and stop, ignoring continue.
                    if group.next_node:
                        matched_next_node = group.next_node
                        break

                    # Step 5: No route on this row — honor continue flag (fall through if set).
                    if not group.continue_flag:
                        break

                # Every raise site names its condition or prompt in the message.
                except ClassificationDecisionTableNodeError as e:
                    logger.warning(
                        "Classification decision table '{}' routed to its error node: {}",
                        self.node_name,
                        e,
                    )
                    return await route_to_error_node(
                        state, writer, public_error=ErrorDetailSchema(code=e.code, detail=str(e))
                    )
                except (TokenBudgetReached, SpendLimitReached):
                    raise
                # Raw text can name internal hosts or paths: it is logged, never streamed.
                except Exception as e:
                    return await route_to_error_node(state, writer, public_error=None, error=e)

            decision_vars["result_node"] = (
                matched_next_node or self.node_data.default_next_node or END
            )

            # Execute post-computation (sandboxed via RunPythonCodeService)
            try:
                await self._execute_post_computation(state)
            except (ClassificationDecisionTableNodeError, InvalidStatePathError) as e:
                logger.error(f"Post-computation error: {e}")
                return await route_to_error_node(
                    state, writer, public_error=ErrorDetailSchema(code=e.code, detail=str(e))
                )

            logger.debug(
                "Classification table '{}' result: result_node={}",
                self.node_name,
                decision_vars["result_node"],
            )

            msg = self.custom_session_message_writer.add_finish_message(
                session_id=self.session_id,
                node_name=self.node_name,
                writer=writer,
                output=decision_vars["result_node"],
                execution_order=self.execution_order(state),
                state=state,
                node_type=self.TYPE,
                matched_condition=matched_condition_name,
            )
            await self._publish_message(msg)

            return state

        # Build the subgraph: enter → evaluate → END
        self._graph_builder.add_node(enter_node, enter_node_function)
        self._graph_builder.add_node(evaluate_node, evaluate_node_function)
        self._graph_builder.add_edge(START, enter_node)
        self._graph_builder.add_edge(enter_node, evaluate_node)
        self._graph_builder.add_edge(evaluate_node, END)

        return self._graph_builder.compile()
