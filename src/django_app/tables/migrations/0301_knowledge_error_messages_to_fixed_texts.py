"""Replace the raw indexing errors stored on RAGs and documents with a fixed text.

The knowledge service now stores one of a few fixed sentences in `error_message` of a
naive RAG, a naive RAG document and a graph RAG, which django_app shows to the user.
Rows written before that hold the raw error: ids, component names, provider responses
or paths. This keeps a value that is exactly one of the fixed sentences and replaces any
other non-null value with the server-error sentence. The sentences the service builds
from the caller's input (an unsupported value, an undecryptable field) can't be told
apart from raw text, so they are replaced too.

Each table is updated in SQL, one primary-key range of BATCH_SIZE rows per statement,
soft-deleted rows included. The migration is not atomic: each statement commits on its
own, so no statement holds a table for long. Rerunning is safe: a replaced value is one
of the kept sentences. There is no reverse: the raw text is gone.
"""

from django.db import migrations
from django.db.models import Max, Min

BATCH_SIZE = 5000

# Frozen copy of the knowledge service's stored sentences that hold no placeholder: a
# migration must keep doing what it did when it was written, whatever the service
# rewords later.
SERVER_ERROR_MESSAGE = "Indexing failed because of a server error."
KEPT_MESSAGES = [
    SERVER_ERROR_MESSAGE,
    "Failed to index all documents.",
    "The filter column and the filter value must be set together.",
    "The text couldn't be extracted from the file.",
    "The text couldn't be split into chunks.",
    "The text couldn't be embedded.",
    "The document produced no chunks.",
    "The knowledge source has no embedding settings.",
    "The document wasn't found.",
    "The knowledge source has no documents.",
    "The knowledge source has no graph settings.",
    "The document's chunks weren't indexed.",
    "The graph isn't indexed yet.",
    "The knowledge source wasn't found.",
    "The knowledge source can't be removed while it's being processed.",
    "The knowledge source is being indexed.",
    "The entity wasn't found in the graph.",
    "The relationship wasn't found in the graph.",
    "The graph files aren't ready yet.",
]

_REPLACE_SQL = """
UPDATE {table}
SET error_message = %(server_error_message)s
WHERE {primary_key} BETWEEN %(first_id)s AND %(last_id)s
    AND error_message IS NOT NULL
    AND error_message <> ALL(%(kept_messages)s)
"""

# The tables the knowledge service writes `error_message` to.
_MODEL_NAMES = ["NaiveRag", "NaiveRagDocumentConfig", "GraphRag"]


def _replace_in_primary_key_ranges(schema_editor, model) -> None:
    alias = schema_editor.connection.alias
    primary_key = model._meta.pk
    # The base manager, so soft-deleted rows are cleaned too.
    bounds = model._base_manager.using(alias).aggregate(
        first_id=Min(primary_key.attname), last_id=Max(primary_key.attname)
    )
    if bounds["first_id"] is None:
        return
    sql = _REPLACE_SQL.format(
        table=schema_editor.quote_name(model._meta.db_table),
        primary_key=schema_editor.quote_name(primary_key.column),
    )
    values = {"server_error_message": SERVER_ERROR_MESSAGE, "kept_messages": KEPT_MESSAGES}
    # Outside an atomic migration the connection autocommits: each statement is its
    # own transaction.
    with schema_editor.connection.cursor() as cursor:
        for first_id in range(bounds["first_id"], bounds["last_id"] + 1, BATCH_SIZE):
            cursor.execute(
                sql, {**values, "first_id": first_id, "last_id": first_id + BATCH_SIZE - 1}
            )


def replace_raw_error_messages(apps, schema_editor):
    for model_name in _MODEL_NAMES:
        _replace_in_primary_key_ranges(schema_editor, apps.get_model("tables", model_name))


class Migration(migrations.Migration):
    atomic = False

    dependencies = [
        ("tables", "0300_merge_20261127_1700"),
    ]

    operations = [
        migrations.RunPython(replace_raw_error_messages, migrations.RunPython.noop),
    ]
