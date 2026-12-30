from domain.enums import EmbeddingPurpose
from src.shared.litellm_model_names import PROVIDER_ALIASES


def embedding_call_arguments(parameters: dict) -> dict:
    """Return an embedding config's stored settings as LiteLLM arguments.

    A null setting is "not set" and is left out, so the provider keeps its own default.
    `task_type` is stored lowercase, as the model catalog offers it, but LiteLLM sends it
    to Gemini unchanged and Gemini's TaskType values are uppercase (`RETRIEVAL_DOCUMENT`).
    """
    arguments = {name: value for name, value in parameters.items() if value is not None}
    if "task_type" in arguments:
        arguments["task_type"] = arguments["task_type"].upper()
    return arguments


def embedding_purpose_arguments(provider: str, model: str, purpose: EmbeddingPurpose) -> dict:
    """Return the LiteLLM arguments telling `provider` what the embedded text is for.

    Merge them over `embedding_call_arguments`: a query replaces a Gemini config's stored
    `task_type`, which describes its documents. Empty for a provider that is not told.

    Args:
        provider: Provider row name, in any case.
        model: Model name, with or without a provider prefix.
    """
    provider = provider.lower().strip()
    provider = PROVIDER_ALIASES.get(provider, provider)
    is_query = purpose is EmbeddingPurpose.QUERY
    if provider == "cohere":
        return {"input_type": "search_query" if is_query else "search_document"}
    # Google's docs say `task_type` cannot be used with gemini-embedding-2, so none is added.
    takes_task_type = not model.rsplit("/", 1)[-1].startswith("gemini-embedding-2")
    if provider == "gemini" and is_query and takes_task_type:
        return {"task_type": "RETRIEVAL_QUERY"}
    return {}
