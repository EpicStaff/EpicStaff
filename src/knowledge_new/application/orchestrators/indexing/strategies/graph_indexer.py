from dataclasses import asdict

import pandas
from application.chunking_limits import check_graph_chunking_limits
from application.commands import RunIndex
from application.orchestrators.indexing.base import AbstractIndexOrchestrator
from application.sealed_secrets import open_sealed_secrets
from common.utils import utcnow
from domain.enums import DocumentStatusEnum, IndexStatusEnum, KnowledgeErrorCode, SlotEnum
from domain.errors import (
    DocumentContentMissingError,
    GraphRagConfigNotFoundError,
    RagHasNoDocumentsError,
    RagNotFoundError,
    RepositoryError,
)
from domain.models import GraphDocument, GraphPricingConfig, IndexingFailure, Rag
from domain.usage import IndexingRunUsage, UsageTally
from graphrag.api import build_index
from graphrag.config.models.graph_rag_config import GraphRagConfig
from graphrag_input import TextDocument
from graphrag_storage import create_storage
from infrastructure.database.mappers.embedding_arguments import embedding_call_arguments
from infrastructure.database.mappers.graph import graph_rag_cache_config
from infrastructure.file_text_extractors import build_file_text_extractor
from infrastructure.graphrag.model_access import (
    apply_request_access,
    completion_call_arguments,
)
from infrastructure.graphrag.storages import create_storage_config
from infrastructure.graphrag.usage_metrics import GraphSpend, track_usage
from infrastructure.graphrag.vector_stores import (
    create_vector_store_config,
    match_vector_size_to_embedding_model,
)
from infrastructure.token_estimation import qualified_model_name
from infrastructure.usage_cost import embedding_cost, llm_cost, sum_costs
from loguru import logger


class GraphIndexOrchestrator(AbstractIndexOrchestrator):
    async def on_execute(self, command: RunIndex):
        # Claim the documents: load them, read their files and record them as taken by
        # this run in one transaction under the RAG row lock. A reindex also reads
        # documents the run does not take, and an edit may replace their files once the
        # claim commits, so the files are read before it does. A run that cannot start
        # (no config, a secret that fails to decrypt) fails before it claims anything.
        # Document statuses change only when the run finishes.
        is_update_run = False
        target_slot = None
        async with self.uow:
            rag = await self._get_rag_under_uow(command.rag_id, for_update=True)
            documents = await self._get_documents_under_uow(rag.id, command.document_ids)
            if rag.status == IndexStatusEnum.COMPLETED and not self._has_indexed_document(
                documents
            ):
                # Only new documents: graphrag adds them to the index the RAG has.
                is_update_run = True
            else:
                if rag.status == IndexStatusEnum.COMPLETED:
                    documents += await self.uow.graph_rag_repo.get_indexed_documents_excluding(
                        rag_id=rag.id, ids=command.document_ids
                    )
                # A full run replaces every table of the slot it builds in. While the RAG
                # has an index, whatever its status, the run builds in the other slot and
                # switches to it only once it finishes, so a failed or cancelled run leaves
                # the index as it was.
                if rag.processed_at is not None:
                    target_slot = SlotEnum.A if rag.slot == SlotEnum.B else SlotEnum.B
                    self.state["target_slot"] = target_slot
                logger.debug("Full index run of RAG(id={}) into slot {}.", rag.id, target_slot)
            secrets = open_sealed_secrets(command, self.cryptographer)
            config = await self._get_config_under_uow(rag.id, target_slot)
            # graphrag chunks with these settings as stored; every chunk also costs an
            # entity-extraction LLM call, so a small step must never reach build_index.
            check_graph_chunking_limits(config.chunking.size, config.chunking.overlap)
            text_documents = await self._read_texts(documents)
            spend = await self._graph_spend_under_uow(rag.id)
            # What the build is made from: an edit cannot replace these files until it ends.
            self.state["indexed_content_hashes"] = {
                document.id: document.content_hash for document in documents
            }
            rag.mark_as_processing(command.document_ids)
            await self.uow.graph_rag_repo.update_rag(rag)
            await self.uow.commit()

        if target_slot is not None:
            # The other slot may still hold what an earlier run left there (a crash, or a
            # clear that failed): graphrag would load its state from that output, and any
            # file this run does not rewrite would end up in the index it switches to.
            await self._clear_slot_storage(rag.id, target_slot)

        embedding_model = config.embedding_models["default_embedding_model"]
        completion_model = config.completion_models["default_completion_model"]
        embedding_arguments = embedding_call_arguments(command.embedding_parameters)
        completion_arguments = completion_call_arguments(completion_model, command.llm_parameters)
        apply_request_access(
            embedding_model,
            api_key=secrets.embedding_api_key,
            extra_headers=secrets.embedding_extra_headers,
            connection=secrets.embedding_connection,
            call_arguments=embedding_arguments,
            main_secret_argument=command.embedding_main_secret_argument,
        )
        apply_request_access(
            completion_model,
            api_key=secrets.llm_api_key,
            extra_headers=secrets.llm_extra_headers,
            connection=secrets.llm_connection,
            call_arguments=completion_arguments,
            main_secret_argument=command.llm_main_secret_argument,
        )
        config.cache = graph_rag_cache_config(
            rag.id,
            [(completion_model, completion_arguments), (embedding_model, embedding_arguments)],
        )

        input_documents = pandas.DataFrame(data=[asdict(d) for d in text_documents])
        input_documents["human_readable_id"] = input_documents.index
        with track_usage(config, spend) as usage:
            self.state["usage"] = usage
            await match_vector_size_to_embedding_model(config, embedding_model)
            results = await build_index(
                config=config,
                input_documents=input_documents,
                is_update_run=is_update_run,
            )

        # graphrag may swallow a refusal and finish the workflow with empty output, so
        # the refusal is checked before an empty error list is taken as success. The RAG
        # then names the limit rather than the workflows the limit failed.
        if spend is not None and spend.refusal is not None:
            await self._update_status_of_documents(
                rag.id, command.document_ids, status=DocumentStatusEnum.FAILED
            )
            raise spend.refusal

        errors = {r.workflow: r.error for r in results if r.error is not None}
        if errors:
            await self._update_status_of_documents(
                rag.id, command.document_ids, status=DocumentStatusEnum.FAILED
            )
            raise ExceptionGroup(
                f"GraphRAG indexing failed for RAG(id={rag.id}) "
                f"in workflow(s): {', '.join(errors.keys())}.",
                list(errors.values()),
            )

        await self._update_status_of_documents(
            rag.id,
            command.document_ids,
            DocumentStatusEnum.COMPLETED,
            indexed_content_hashes=self.state["indexed_content_hashes"],
        )
        await self._record_usage(rag.id)
        await self._finish_rag(rag, command.document_ids)

        logger.info("Finished indexing in RAG(id={}, status={}).", rag.id, rag.status.value)

    async def on_cancel(self, command: RunIndex):
        if self.state.get("finished"):
            return
        rag: Rag | None = self.state.get("rag")
        target_slot: SlotEnum | None = self.state.get("target_slot")

        if rag:
            rag.mark_as_cancelled()
            rag.finish_document(*command.document_ids)
            await self._update_rag(rag)
            await self._record_usage(rag.id)
            if target_slot:
                await self._clear_slot_storage(rag.id, target_slot)

    async def on_error(self, command: RunIndex, error: Exception):
        if self.state.get("finished"):
            return
        rag: Rag | None = self.state.get("rag")
        target_slot: SlotEnum | None = self.state.get("target_slot")

        if rag:
            rag.mark_as_failed(IndexingFailure.from_error(error))
            rag.finish_document(*command.document_ids)
            await self._update_rag(rag)
            await self._record_usage(rag.id)
            if target_slot:
                await self._clear_slot_storage(rag.id, target_slot)

    async def _get_rag_under_uow(self, rag_id: int, *, for_update: bool = False) -> Rag:
        rag = await self.uow.graph_rag_repo.get_rag(rag_id=rag_id, for_update=for_update)
        if rag is None:
            raise RagNotFoundError(rag_id=rag_id)
        self.state["rag"] = rag
        return rag

    async def _get_config_under_uow(self, rag_id: int, slot: SlotEnum) -> GraphRagConfig:
        config = await self.uow.graph_rag_repo.get_config(rag_id=rag_id, slot=slot)
        if not config:
            raise GraphRagConfigNotFoundError(rag_id=rag_id)
        return config

    async def _record_usage(self, rag_id: int):
        """Store what the run consumed on the RAG, once per run.

        Token counts are only what graphrag's responses reported; the cost is None when
        the embedding or LLM model has no price. A failure to store is logged, not
        raised: the index already succeeded or failed on its own terms.
        """
        tally = self.state.pop("usage", None)
        spend: GraphSpend | None = self.state.pop("spend", None)
        if tally is None or tally.is_empty:
            return
        if spend is not None:
            await spend.record(tally)
        try:
            async with self.uow:
                pricing = await self.uow.graph_rag_repo.get_pricing_config(rag_id=rag_id)
                run = IndexingRunUsage(
                    embedding_tokens=tally.embedding_tokens,
                    llm_input_tokens=tally.llm_input_tokens,
                    llm_output_tokens=tally.llm_output_tokens,
                    cost_usd=self._cost_usd(tally, pricing),
                    completed_at=utcnow(),
                )
                await self.uow.graph_rag_repo.add_indexing_usage(rag_id=rag_id, run=run)
                await self.uow.commit()
        except RepositoryError as error:
            logger.warning("Could not store indexing usage of RAG(id={}): {}", rag_id, error)

    async def _graph_spend_under_uow(self, rag_id: int) -> GraphSpend | None:
        """Charge the run to the organisation as it goes; None for an unmetered run.

        An unpriced model, or a pricing config that is gone, counts as $0.
        """
        if self.spend_meter is None:
            return None
        pricing = await self.uow.graph_rag_repo.get_pricing_config(rag_id=rag_id)
        spend = GraphSpend(
            self.spend_meter,
            lambda tally: sum(cost or 0.0 for cost in self._component_costs(tally, pricing)),
        )
        self.state["spend"] = spend
        return spend

    @classmethod
    def _cost_usd(cls, tally: UsageTally, pricing: GraphPricingConfig | None) -> float | None:
        """None when the RAG's pricing config is gone or a model has no price."""
        return sum_costs(*cls._component_costs(tally, pricing))

    @staticmethod
    def _component_costs(
        tally: UsageTally, pricing: GraphPricingConfig | None
    ) -> tuple[float | None, float | None]:
        """Return the embedding and the LLM cost of `tally`; each is None when unpriced."""
        if pricing is None:
            return None, None
        return (
            embedding_cost(
                qualified_model_name(pricing.embedding.provider, pricing.embedding.model),
                tally.embedding_tokens,
            ),
            llm_cost(
                qualified_model_name(pricing.llm_provider, pricing.llm_model),
                tally.llm_input_tokens,
                tally.llm_output_tokens,
                pricing.input_cost_per_token,
                pricing.output_cost_per_token,
            ),
        )

    async def _get_documents_under_uow(
        self, rag_id: int, ids: frozenset[int]
    ) -> list[GraphDocument]:
        documents = await self.uow.graph_rag_repo.get_documents(rag_id=rag_id, ids=ids)

        if not documents:
            raise RagHasNoDocumentsError(rag_id=rag_id)
        return documents

    async def _update_rag(self, rag: Rag):
        async with self.uow:
            await self.uow.graph_rag_repo.update_rag(rag)
            await self.uow.commit()

    def _has_indexed_document(self, documents: list[GraphDocument]) -> bool:
        return any(d.status == DocumentStatusEnum.COMPLETED for d in documents)

    async def _read_texts(self, documents: list[GraphDocument]) -> list[TextDocument]:
        """Read every document's file and extract its text, as graphrag takes it.

        graphrag indexes all documents in one run, so a missing file fails the whole run
        before it starts; the error names every document whose file is missing.

        Raises:
            DocumentContentMissingError: Some documents' files are gone from storage.
            ContentStorageUnavailableError: The storage could not be reached.
        """
        text_documents: list[TextDocument] = []
        missing_names: list[str] = []
        for document in documents:
            try:
                content = await self.content_reader.read(document.content_key)
            except DocumentContentMissingError:
                missing_names.append(document.name)
                continue
            text = await build_file_text_extractor(document.extension).extract(content)
            text_documents.append(
                TextDocument(
                    id=str(document.id),
                    text=text,
                    title=document.name,
                    creation_date=document.created_at.isoformat(),
                    raw_data={"status": document.status},
                )
            )
        if missing_names:
            raise DocumentContentMissingError(
                documents=", ".join(f"'{name}'" for name in missing_names)
            )
        return text_documents

    async def _update_status_of_documents(
        self,
        rag_id: int,
        ids: frozenset[int],
        status: DocumentStatusEnum,
        indexed_content_hashes: dict[int, str | None] | None = None,
    ):
        async with self.uow:
            await self.uow.graph_rag_repo.update_status_of_documents(
                rag_id=rag_id,
                ids=ids,
                status=status,
            )
            if indexed_content_hashes:
                await self.uow.graph_rag_repo.record_indexed_content_hashes(
                    rag_id=rag_id, content_hashes=indexed_content_hashes
                )
            await self.uow.commit()

    async def _finish_rag(self, rag: Rag, document_ids: set[int]):
        old_slot = rag.slot
        target_slot = self.state.get("target_slot")

        async with self.uow:
            rag.finish_document(*document_ids)

            has_outdated = await self.uow.graph_rag_repo.has_outdated_document(rag_id=rag.id)
            has_completed = await self.uow.graph_rag_repo.has_completed_document(rag_id=rag.id)
            has_failed = await self.uow.graph_rag_repo.has_failed_document(rag_id=rag.id)

            if has_outdated:
                rag.mark_as_outdated()
            elif rag.indexing_document_ids:
                rag.status = IndexStatusEnum.PROCESSING
            elif has_completed:
                rag.mark_as_completed()
            elif has_failed:
                rag.mark_as_failed(IndexingFailure(code=KnowledgeErrorCode.ALL_DOCUMENTS_FAILED))
            else:
                rag.mark_as_new()
                # need to delete indexing result of graph rag

            if not has_outdated:
                rag.outdated_reasons.clear()

            if target_slot:
                rag.slot = target_slot
                # The target now holds the finished index and is the slot the RAG is saved
                # with, so `on_error` and `on_cancel` must not clear it: not when the old
                # slot fails to clear below, nor when the run is cancelled before the commit.
                del self.state["target_slot"]
            # Stamp whenever build_index finished and a slot now holds an index a run can
            # search: COMPLETED (every submitted doc indexed) and PARTIAL (some failed,
            # some indexed) both leave a usable index. NEW (every indexed doc was removed)
            # means the RAG has no new index to stamp — the old stamp, if any, stays.
            # FAILED / CANCELLED runs never reach this block (handled by on_error /
            # on_cancel), so the earlier stamp survives them too.
            if rag.status in (IndexStatusEnum.COMPLETED, IndexStatusEnum.PARTIAL):
                rag.processed_at = utcnow()

            await self.uow.graph_rag_repo.update_rag(rag=rag)
            await self.uow.commit()
            # The run is finished: a cancel or error from here on (closing the unit of
            # work, clearing the old slot) must not relabel the RAG or touch its slots.
            self.state["finished"] = True

        if target_slot:
            try:
                await self._clear_slot_storage(rag.id, old_slot)
            except Exception as error:  # the run succeeded: its index is saved and searched
                # Leftovers in the old slot cost storage only: it is the next rebuild's
                # target, and that run clears it before it builds.
                logger.warning(
                    "Could not clear slot {} of graph RAG {} after switching to slot {}: {!r}",
                    old_slot,
                    rag.id,
                    target_slot,
                    error,
                )

    @staticmethod
    def _swap_slot_for_config(target_slot: SlotEnum, rag_id: int, config: GraphRagConfig):
        config.input_storage = create_storage_config(rag_id=rag_id, subdir=f"{target_slot}/input")
        config.output_storage = create_storage_config(rag_id=rag_id, subdir=f"{target_slot}/output")
        config.update_output_storage = create_storage_config(
            rag_id=rag_id, subdir=f"{target_slot}/update_output"
        )
        config.vector_store = create_vector_store_config(rag_id=rag_id, subdir=target_slot)

    @staticmethod
    async def _clear_slot_storage(rag_id: int, target_slot: SlotEnum):
        storage_config = create_storage_config(rag_id=rag_id, subdir=target_slot)
        storage = create_storage(storage_config)
        await storage.clear()
