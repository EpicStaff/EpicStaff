"""Knowledge choices that code outside this app reads while its models load.

Free of model imports on purpose: `tables.models.graph_models` and `knowledge.constants`
import it at load time, and importing `knowledge.models` from there would form an import
cycle with `tables.models`.
"""

from django.db import models


class RagType(models.TextChoices):
    NAIVE = "naive"
    GRAPH = "graph"


class GraphRagSearchMethod(models.TextChoices):
    BASIC = "basic", "Basic Search"
    LOCAL = "local", "Local Search"
    GLOBAL = "global", "Global Search"
    DRIFT = "drift", "Drift Search"


class DocumentFileType(models.TextChoices):
    PDF = "pdf"
    CSV = "csv"
    DOCX = "docx"
    TXT = "txt"
    JSON = "json"
    HTML = "html"
    MD = "md"
