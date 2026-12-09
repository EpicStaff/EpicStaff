import lancedb
import pyarrow as pa
import settings
from domain.errors import EmbeddingError
from graphrag.config.models.graph_rag_config import GraphRagConfig
from graphrag_llm.config import ModelConfig
from graphrag_llm.embedding import create_embedding
from graphrag_vectors import register_vector_store
from graphrag_vectors.lancedb import LanceDBVectorStore
from graphrag_vectors.vector_store_config import VectorStoreConfig


def create_vector_store_config(
    rag_id: int,
    subdir: str | None = None,
    type: str = "s3_lancedb",
    endpoint: str = settings.STORAGE_ENDPOINT,
    bucket: str = settings.KNOWLEDGE_BUCKET,
    access_key: str = settings.STORAGE_ACCESS_KEY,
    secret_key: str = settings.STORAGE_SECRET_KEY,
) -> VectorStoreConfig:
    if subdir:
        db_uri = f"s3://{bucket}/graphrag/rag_{rag_id}/{subdir}/lancedb"
    else:
        db_uri = f"s3://{bucket}/graphrag/rag_{rag_id}/lancedb"
    return VectorStoreConfig(
        type=type,
        db_uri=db_uri,
        endpoint=endpoint,
        access_key=access_key,
        secret_key=secret_key,
    )


async def match_vector_size_to_embedding_model(
    config: GraphRagConfig, embedding_model: ModelConfig
) -> None:
    """Size the vector store, and each of its index schemas, to the model's vectors.

    LanceDB stores vectors in a fixed-size column, so the size must be known before graphrag
    creates the tables. It is measured with one embedding call rather than looked up: it
    depends on the model and on the call arguments (`dimensions` shortens some models'
    vectors), and litellm's model map neither covers custom models nor knows `dimensions`.
    The call goes through the model config graphrag indexes with, so the same arguments
    and credentials apply.

    Raises:
        EmbeddingError: The probe call failed or returned an empty vector.
    """
    client = create_embedding(embedding_model)
    try:
        response = await client.embedding_async(input=["a"])
    except Exception as error:
        # Provider and model only: the cause can carry the key or connection values.
        raise EmbeddingError(
            embedder=type(client).__name__,
            provider=embedding_model.model_provider,
            model=embedding_model.model,
        ) from error
    vector_size = len(response.first_embedding)
    if vector_size == 0:
        raise EmbeddingError(
            embedder=type(client).__name__,
            provider=embedding_model.model_provider,
            model=embedding_model.model,
        )
    config.vector_store.vector_size = vector_size
    for index_schema in config.vector_store.index_schema.values():
        index_schema.vector_size = vector_size


_FIELD_TYPES = {"str": pa.string(), "int": pa.int64(), "float": pa.float32(), "bool": pa.bool_()}


def _build_storage_options(
    endpoint: str,
    access_key: str | None,
    secret_key: str | None,
) -> dict[str, str]:
    secure = endpoint.startswith("https")
    return {
        "aws_access_key_id": access_key or "",
        "aws_secret_access_key": secret_key or "",
        "aws_endpoint": endpoint,
        "allow_http": "false" if secure else "true",
    }


class S3LanceDBVectorStore(LanceDBVectorStore):
    def __init__(
        self,
        *,
        endpoint: str | None = None,
        access_key: str | None = None,
        secret_key: str | None = None,
        storage_options: dict[str, str] | None = None,
        **kwargs,
    ) -> None:
        super().__init__(**kwargs)
        if storage_options is None and endpoint is not None:
            storage_options = _build_storage_options(endpoint, access_key, secret_key)
        self._storage_options = storage_options

    def connect(self) -> None:
        self.db_connection = lancedb.connect(self.db_uri, storage_options=self._storage_options)
        if self.index_name and self.index_name in self.db_connection.list_tables().tables:
            self.document_collection = self.db_connection.open_table(self.index_name)

    def create_index(self) -> None:
        # graphrag's version builds an IVF_FLAT index on a one-row zero-vector placeholder and
        # then deletes the row: an index with one meaningless centroid that every real row is
        # added outside of (before lancedb 0.41 the delete dropped it again and the build only
        # left lance's shuffle files behind in TMPDIR). The empty table is created from its
        # schema alone instead, and search stays an exact scan.
        schema = pa.schema(
            [
                pa.field(self.id_field, pa.string()),
                pa.field(self.vector_field, pa.list_(pa.float32(), self.vector_size)),
                pa.field(self.create_date_field, pa.string()),
                pa.field(self.update_date_field, pa.string()),
                *(pa.field(name, _FIELD_TYPES[kind]) for name, kind in self.fields.items()),
            ]
        )
        self.document_collection = self.db_connection.create_table(
            self.index_name or "", schema=schema, mode="overwrite"
        )


register_vector_store("s3_lancedb", S3LanceDBVectorStore)
