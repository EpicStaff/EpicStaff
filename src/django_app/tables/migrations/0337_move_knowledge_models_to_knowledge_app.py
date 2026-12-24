"""Drop the knowledge models from tables state; the knowledge app owns the same tables now."""

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('agents', '0029_surface_knowledge_to_knowledge_app'),
        ('knowledge', '0001_initial'),
        ('tables', '0336_session_time_to_live_used'),
    ]

    operations = [
        # State only: knowledge owns the same tables now, so neither the tables nor their
        # constraints may be dropped or altered.
        migrations.SeparateDatabaseAndState(
            state_operations=[
                migrations.RemoveField(
                    model_name='graphrag',
                    name='base_rag_type',
                ),
                migrations.RemoveField(
                    model_name='naiverag',
                    name='base_rag_type',
                ),
                migrations.RemoveField(
                    model_name='documentmetadata',
                    name='document_content',
                ),
                migrations.RemoveField(
                    model_name='documentmetadata',
                    name='source_collection',
                ),
                migrations.RemoveField(
                    model_name='naiveragdocumentconfig',
                    name='document',
                ),
                migrations.RemoveField(
                    model_name='graphragdocument',
                    name='document',
                ),
                migrations.RemoveField(
                    model_name='graphrag',
                    name='embedder',
                ),
                migrations.RemoveField(
                    model_name='graphrag',
                    name='index_config',
                ),
                migrations.RemoveField(
                    model_name='graphrag',
                    name='llm',
                ),
                migrations.RemoveField(
                    model_name='graphragdocument',
                    name='graph_rag',
                ),
                migrations.RemoveField(
                    model_name='naiverag',
                    name='embedder',
                ),
                migrations.RemoveField(
                    model_name='naiveragdocumentconfig',
                    name='naive_rag',
                ),
                migrations.RemoveField(
                    model_name='naiveragchunk',
                    name='naive_rag_document_config',
                ),
                migrations.RemoveField(
                    model_name='naiveragembedding',
                    name='chunk',
                ),
                migrations.RemoveField(
                    model_name='naiveragembedding',
                    name='naive_rag_document_config',
                ),
                migrations.RemoveField(
                    model_name='naiveragpreviewchunk',
                    name='naive_rag_document_config',
                ),
                migrations.RemoveField(
                    model_name='sourcecollection',
                    name='created_by',
                ),
                migrations.RemoveField(
                    model_name='sourcecollection',
                    name='org',
                ),
                migrations.AlterField(
                    model_name='knowledgenode',
                    name='source_collection',
                    field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, to='knowledge.sourcecollection'),
                ),
                migrations.DeleteModel(
                    name='BaseRagType',
                ),
                migrations.DeleteModel(
                    name='DocumentContent',
                ),
                migrations.DeleteModel(
                    name='DocumentMetadata',
                ),
                migrations.DeleteModel(
                    name='GraphRagIndexConfig',
                ),
                migrations.DeleteModel(
                    name='GraphRag',
                ),
                migrations.DeleteModel(
                    name='GraphRagDocument',
                ),
                migrations.DeleteModel(
                    name='NaiveRag',
                ),
                migrations.DeleteModel(
                    name='NaiveRagChunk',
                ),
                migrations.DeleteModel(
                    name='NaiveRagEmbedding',
                ),
                migrations.DeleteModel(
                    name='NaiveRagDocumentConfig',
                ),
                migrations.DeleteModel(
                    name='NaiveRagPreviewChunk',
                ),
                migrations.DeleteModel(
                    name='SourceCollection',
                ),
            ],
            database_operations=[],
        ),
    ]
