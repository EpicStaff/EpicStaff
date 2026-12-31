import asyncio
import json
import logging
from collections import defaultdict
from collections.abc import Iterable, Iterator
from dataclasses import dataclass

from ai_models.models import LLMConfig
from asgiref.sync import async_to_sync, sync_to_async
from src.shared.spend import SpendSource, record
from tables.constants.cdt_explanation_limits import (
    MAX_EXPLANATION_TEXT_LENGTH,
    MAX_GENERATED_BY_LENGTH,
)
from tables.exceptions import (
    CdtExplainLLMConfigInvalidError,
    CdtExplainLLMConfigMissingKeyError,
    CdtExplainLLMConfigNotFoundError,
    CdtExplainTimedOutError,
    CdtExplainUpstreamError,
    ClassificationDecisionTableNodeNotFoundError,
    ConfigNeedsReviewError,
    ModelNotAllowedError,
)
from tables.models.graph_models import ClassificationDecisionTableNode
from tables.services.llm_clients import get_llm_client
from tables.services.llm_clients.base import (
    DoneEvent,
    InvalidLLMConfigError,
    TokenEvent,
    UnsupportedLLMProviderError,
)
from tables.services.redis_service import RedisService
from tables.services.run_admission import RunKind, RunSubject, assert_run_admitted
from tables.services.secrets.pinned_principal_rules import pinned_principal_of_user

from .context import render_user_message
from .output_schema import CDT_EXPLAIN_OUTPUT_SCHEMA
from .system_prompt import build_system_prompt, section_key

logger = logging.getLogger(__name__)

BATCH_SIZE = 6
MAX_CONCURRENCY = 5
# Under nginx's default 60s proxy_read_timeout for /api (nginx/templates/default.conf.template):
# past it the client already has a 504 and the result is thrown away, while the sync view
# would still hold its admission slot.
EXPLAIN_REQUEST_DEADLINE_SECONDS = 55


@dataclass
class ExplainResult:
    explanations: list[dict]
    failures: list[dict]
    generated_by: str


class CdtExplainService:
    """Generates plain-language explanations of CDT steps.

    Block content comes from the request body, not the database: the dialog opens
    over a panel that may hold unsaved edits, and the explanation has to describe
    what the user is looking at. The node id is used for org scoping only.
    """

    def explain(
        self, *, pk, org_id: int, llm_config_id: int, table: dict, blocks: list[dict], user
    ) -> ExplainResult:
        self._assert_node_visible(pk, org_id)
        llm_config = self._get_llm_config_or_404(llm_config_id, org_id)
        # The explanation calls the model as a run would, so it is admitted like one.
        assert_run_admitted(RunSubject(RunKind.LLM_CONFIG, llm_config.pk, org_id))

        try:
            client = get_llm_client(
                llm_config,
                output_schema=CDT_EXPLAIN_OUTPUT_SCHEMA,
                principal=pinned_principal_of_user(user),
            )
        except UnsupportedLLMProviderError as exc:
            raise CdtExplainLLMConfigNotFoundError(llm_config_id) from exc
        except (InvalidLLMConfigError, ConfigNeedsReviewError, ModelNotAllowedError) as exc:
            raise CdtExplainLLMConfigInvalidError(str(exc)) from exc

        batches = list(self._batches(blocks))
        texts, batch_errors = async_to_sync(self._run_batches)(client, table, batches, org_id)

        if len(batch_errors) == len(batches):
            # Before the key check: a slow keyless model (Ollama, vLLM) would otherwise be
            # told it lacks a key.
            if all(isinstance(error, TimeoutError) for error in batch_errors):
                raise CdtExplainTimedOutError()
            if llm_config.api_key_secret_id is None:
                raise CdtExplainLLMConfigMissingKeyError(llm_config_id)
            raise CdtExplainUpstreamError()

        generated_by = self._model_label(llm_config)
        explanations, failures = [], []
        for block in blocks:
            text = texts.get(block["id"])
            if isinstance(text, str) and text:
                # Clamped so a generated explanation always fits what a node can store.
                explanations.append(
                    {
                        "id": block["id"],
                        "text": text[:MAX_EXPLANATION_TEXT_LENGTH],
                        "generated_by": generated_by,
                    }
                )
            else:
                failures.append(
                    {"id": block["id"], "detail": "No explanation was generated for this step."}
                )
        return ExplainResult(explanations, failures, generated_by)

    @staticmethod
    def _assert_node_visible(pk, org_id: int) -> None:
        exists = ClassificationDecisionTableNode.objects.filter(
            pk=pk, graph__org_id=org_id
        ).exists()
        if not exists:
            raise ClassificationDecisionTableNodeNotFoundError(pk)

    @staticmethod
    def _get_llm_config_or_404(llm_config_id: int, org_id: int) -> LLMConfig:
        # Binned configs too, so the refusal says so: `get_llm_client` refuses one.
        config = (
            LLMConfig.all_objects.select_related("model__llm_provider")
            .filter(pk=llm_config_id, org_id=org_id)
            .first()
        )
        if config is None:
            raise CdtExplainLLMConfigNotFoundError(llm_config_id)
        return config

    @staticmethod
    def _model_label(llm_config: LLMConfig) -> str:
        model = llm_config.model
        label = (model.name if model and model.name else llm_config.custom_name) or "Default LLM"
        # Both names are unbounded text, but the frontend stores this label as an
        # explanation's `generatedBy`, which is capped.
        return label[:MAX_GENERATED_BY_LENGTH]

    @staticmethod
    def _batches(blocks: list[dict]) -> Iterator[list[dict]]:
        groups: dict[str, list[dict]] = defaultdict(list)
        for block in blocks:
            groups[section_key(block["block"])].append(block)
        for key in sorted(groups):
            items = groups[key]
            for start in range(0, len(items), BATCH_SIZE):
                yield items[start : start + BATCH_SIZE]

    async def _run_batches(
        self, client, table: dict, batches: list[list[dict]], org_id: int
    ) -> tuple[dict[str, str], list[BaseException]]:
        semaphore = asyncio.Semaphore(MAX_CONCURRENCY)
        loop = asyncio.get_running_loop()
        deadline = loop.time() + EXPLAIN_REQUEST_DEADLINE_SECONDS

        async def guarded(batch):
            async with asyncio.timeout_at(deadline):
                await semaphore.acquire()
            # The call gets the time left rather than an outer deadline: the client closes
            # the provider stream when its own limit runs out, not when it is cancelled.
            try:
                return await self._explain_batch(
                    client, table, batch, org_id, time_limit_seconds=deadline - loop.time()
                )
            finally:
                semaphore.release()

        results = await asyncio.gather(
            *(guarded(batch) for batch in batches), return_exceptions=True
        )

        texts: dict[str, str] = {}
        errors: list[BaseException] = []
        for batch, result in zip(batches, results, strict=False):
            if isinstance(result, BaseException):
                errors.append(result)
                # %r: a TimeoutError from the deadline has an empty message.
                logger.warning(
                    "CDT explain batch failed (%d step(s)): %r",
                    len(batch),
                    result,
                    exc_info=result,
                )
                continue
            texts.update(result)
        return texts, errors

    async def _explain_batch(
        self, client, table: dict, batch: list[dict], org_id: int, *, time_limit_seconds: float
    ) -> dict[str, str]:
        messages = [
            {"role": "system", "content": build_system_prompt(b["block"] for b in batch)},
            {"role": "user", "content": render_user_message(table, batch)},
        ]

        chunks: list[str] = []
        async for event in client.stream_completion(
            messages, [], time_limit_seconds=time_limit_seconds
        ):
            if isinstance(event, DoneEvent):
                if event.usage is not None:
                    # Counted as flow assistant spend, as explanations have no source of their own.
                    # The sync client: `explain` is sync and reaches here through async_to_sync,
                    # which outside ASGI runs each call in a new event loop, and a pooled async
                    # connection cannot cross loops.
                    await sync_to_async(record)(
                        RedisService().redis_client,
                        org_id=org_id,
                        usage=event.usage,
                        source=SpendSource.FLOW_ASSISTANT,
                    )
                break
            if isinstance(event, TokenEvent):
                chunks.append(event.content)

        wanted = {b["id"] for b in batch}
        return {
            item["id"]: item["text"]
            for item in self._parse("".join(chunks))
            if item.get("id") in wanted and item.get("text")
        }

    @staticmethod
    def _parse(raw: str) -> Iterable[dict]:
        text = raw.strip()
        if text.startswith("```"):
            fenced = text.split("```")
            text = fenced[1] if len(fenced) > 1 else text.strip("`")
            text = text.removeprefix("json").strip()
        try:
            payload = json.loads(text)
        except json.JSONDecodeError as exc:
            raise CdtExplainUpstreamError("The model did not return a usable response.") from exc
        items = payload.get("explanations") if isinstance(payload, dict) else None
        return items if isinstance(items, list) else []
