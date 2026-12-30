"""Take over the knowledge models from tables in migration state only; the tables stay as they are."""

import django.contrib.postgres.fields
import django.db.models.deletion
import django.db.models.manager
import knowledge.models.graphrag_models
import pgvector.django.vector
import uuid
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    initial = True

    dependencies = [
        ('ai_models', '0019_decisionconfig_catalog_providers'),
        # The tables exist from here; this migration only takes them over in state.
        ('tables', '0337_outdate_cohere_naive_rags'),
        ('rbac', '0020_organizationconfig_retention_timezone'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        # State only: the tables keep their names (Meta.db_table) and their constraints and
        # indexes keep the names they had under tables, so no SQL runs.
        migrations.SeparateDatabaseAndState(
            state_operations=[
                migrations.CreateModel(
                    name='BaseRagType',
                    fields=[
                        ('active', models.BooleanField(db_default=True, default=True)),
                        ('soft_deleted_at', models.DateTimeField(blank=True, null=True)),
                        ('soft_delete_batch', models.UUIDField(blank=True, db_index=True, null=True)),
                        ('rag_type_id', models.AutoField(primary_key=True, serialize=False)),
                        ('rag_type', models.CharField(choices=[('naive', 'Naive'), ('graph', 'Graph')], max_length=30)),
                    ],
                    options={
                        'db_table': 'tables_baseragtype',
                        'abstract': False,
                        'base_manager_name': 'all_objects',
                        'default_manager_name': 'objects',
                    },
                    managers=[
                        ('objects', django.db.models.manager.Manager()),
                        ('all_objects', django.db.models.manager.Manager()),
                    ],
                ),
                migrations.CreateModel(
                    name='DocumentContent',
                    fields=[
                        ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                        ('object_key', models.CharField(help_text='Key of the stored file in the knowledge bucket.', max_length=512, unique=True)),
                        ('content_hash', models.CharField(help_text="SHA-256 of the stored file's bytes, as hex.", max_length=64)),
                    ],
                    options={
                        'db_table': 'tables_documentcontent',
                    },
                ),
                migrations.CreateModel(
                    name='GraphRagIndexConfig',
                    fields=[
                        ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                        ('file_type', models.CharField(choices=[('csv', 'CSV'), ('text', 'Text'), ('json', 'JSON')], default='text', help_text='Input file type to use (csv, text, json).', max_length=10)),
                        ('chunk_size', models.PositiveIntegerField(default=1200, help_text='The chunk size to use.')),
                        ('chunk_overlap', models.PositiveIntegerField(default=100, help_text='The chunk overlap to use.')),
                        ('chunk_strategy', models.CharField(choices=[('tokens', 'Tokens'), ('sentence', 'Sentence')], default='tokens', help_text='The chunking strategy to use (tokens or sentence).', max_length=20)),
                        ('entity_types', models.JSONField(default=knowledge.models.graphrag_models.GraphRagIndexConfig.default_entity_types, help_text="The entity extraction types to use. Defaults to ['organization', 'person', 'geo', 'event']")),
                        ('max_gleanings', models.PositiveIntegerField(default=1, help_text='The maximum number of entity gleanings to use.')),
                        ('max_cluster_size', models.PositiveIntegerField(default=10, help_text='The maximum cluster size to use.')),
                    ],
                    options={
                        'db_table': 'graph_rag_index_config',
                    },
                ),
                migrations.CreateModel(
                    name='DocumentMetadata',
                    fields=[
                        ('active', models.BooleanField(db_default=True, default=True)),
                        ('soft_deleted_at', models.DateTimeField(blank=True, null=True)),
                        ('soft_delete_batch', models.UUIDField(blank=True, db_index=True, null=True)),
                        ('document_id', models.AutoField(primary_key=True, serialize=False)),
                        ('file_name', models.CharField(blank=True, max_length=255)),
                        ('file_type', models.CharField(blank=True, choices=[('pdf', 'Pdf'), ('csv', 'Csv'), ('docx', 'Docx'), ('txt', 'Txt'), ('json', 'Json'), ('html', 'Html'), ('md', 'Md')], max_length=10)),
                        ('file_size', models.PositiveIntegerField(help_text='Size in bytes', null=True)),
                        ('document_content', models.ForeignKey(null=True, on_delete=django.db.models.deletion.CASCADE, related_name='metadata_records', to='knowledge.documentcontent')),
                    ],
                    options={
                        'db_table': 'tables_documentmetadata',
                        'base_manager_name': 'all_objects',
                        'default_manager_name': 'objects',
                    },
                    managers=[
                        ('objects', django.db.models.manager.Manager()),
                        ('all_objects', django.db.models.manager.Manager()),
                    ],
                ),
                migrations.CreateModel(
                    name='GraphRag',
                    fields=[
                        ('active', models.BooleanField(db_default=True, default=True)),
                        ('soft_deleted_at', models.DateTimeField(blank=True, null=True)),
                        ('soft_delete_batch', models.UUIDField(blank=True, db_index=True, null=True)),
                        ('graph_rag_id', models.AutoField(primary_key=True, serialize=False)),
                        ('rag_status', models.CharField(choices=[('new', 'New'), ('processing', 'Processing'), ('completed', 'Completed'), ('failed', 'Failed'), ('cancelled', 'Cancelled'), ('outdated', 'Outdated')], default='new', max_length=20)),
                        ('outdated_reasons', models.JSONField(blank=True, default=dict)),
                        ('error_message', models.TextField(blank=True, null=True)),
                        ('indexing_usage', models.JSONField(blank=True, db_default={}, default=dict, editable=False, help_text='Token usage and cost of indexing runs, written by the knowledge service.')),
                        ('indexing_document_config_ids', django.contrib.postgres.fields.ArrayField(base_field=models.PositiveIntegerField(), blank=True, default=list, size=None)),
                        ('slot', models.CharField(choices=[('a', 'A'), ('b', 'B')], default='a', max_length=1)),
                        ('created_at', models.DateTimeField(auto_now_add=True)),
                        ('updated_at', models.DateTimeField(auto_now=True)),
                        ('processed_at', models.DateTimeField(blank=True, null=True)),
                        ('base_rag_type', models.ForeignKey(limit_choices_to={'rag_type': 'graph'}, on_delete=django.db.models.deletion.CASCADE, related_name='graph_rags', to='knowledge.baseragtype')),
                        ('embedder', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, to='ai_models.embeddingconfig')),
                        ('llm', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, to='ai_models.llmconfig')),
                        ('index_config', models.OneToOneField(blank=True, help_text='Index configuration for this GraphRag', null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='graph_rag', to='knowledge.graphragindexconfig')),
                    ],
                    options={
                        'db_table': 'graph_rag',
                        'base_manager_name': 'all_objects',
                        'default_manager_name': 'objects',
                    },
                    managers=[
                        ('objects', django.db.models.manager.Manager()),
                        ('all_objects', django.db.models.manager.Manager()),
                    ],
                ),
                migrations.CreateModel(
                    name='NaiveRag',
                    fields=[
                        ('active', models.BooleanField(db_default=True, default=True)),
                        ('soft_deleted_at', models.DateTimeField(blank=True, null=True)),
                        ('soft_delete_batch', models.UUIDField(blank=True, db_index=True, null=True)),
                        ('naive_rag_id', models.AutoField(primary_key=True, serialize=False)),
                        ('rag_status', models.CharField(choices=[('new', 'New'), ('processing', 'Processing'), ('completed', 'Completed'), ('failed', 'Failed'), ('cancelled', 'Cancelled'), ('partial', 'Partial'), ('outdated', 'Outdated')], default='new', max_length=20)),
                        ('error_message', models.TextField(blank=True, null=True)),
                        ('outdated_reasons', models.JSONField(blank=True, default=dict)),
                        ('indexing_usage', models.JSONField(blank=True, db_default={}, default=dict, editable=False, help_text='Token usage and cost of indexing runs, written by the knowledge service.')),
                        ('indexing_document_config_ids', django.contrib.postgres.fields.ArrayField(base_field=models.PositiveIntegerField(), blank=True, default=list, size=None)),
                        ('created_at', models.DateTimeField(auto_now_add=True)),
                        ('updated_at', models.DateTimeField(auto_now=True)),
                        ('processed_at', models.DateTimeField(blank=True, null=True)),
                        ('base_rag_type', models.ForeignKey(limit_choices_to={'rag_type': 'naive'}, on_delete=django.db.models.deletion.CASCADE, related_name='naive_rags', to='knowledge.baseragtype')),
                        ('embedder', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, to='ai_models.embeddingconfig')),
                    ],
                    options={
                        'db_table': 'tables_naiverag',
                        'base_manager_name': 'all_objects',
                        'default_manager_name': 'objects',
                    },
                    managers=[
                        ('objects', django.db.models.manager.Manager()),
                        ('all_objects', django.db.models.manager.Manager()),
                    ],
                ),
                migrations.CreateModel(
                    name='NaiveRagDocumentConfig',
                    fields=[
                        ('active', models.BooleanField(db_default=True, default=True)),
                        ('soft_deleted_at', models.DateTimeField(blank=True, null=True)),
                        ('soft_delete_batch', models.UUIDField(blank=True, db_index=True, null=True)),
                        ('naive_rag_document_id', models.AutoField(primary_key=True, serialize=False)),
                        ('chunk_strategy', models.CharField(choices=[('token', 'Token'), ('character', 'Character'), ('markdown', 'Markdown'), ('json', 'Json'), ('html', 'Html'), ('csv', 'Csv')], default='token', max_length=20)),
                        ('chunk_size', models.PositiveIntegerField(default=1000, help_text='Size of each chunk (tokens or characters)')),
                        ('chunk_overlap', models.PositiveIntegerField(default=150, help_text='Overlap between consecutive chunks')),
                        ('additional_params', models.JSONField(default=dict, help_text='Strategy-specific params (e.g., separators, headers)')),
                        ('status', models.CharField(choices=[('new', 'New'), ('processing', 'Processing'), ('completed', 'Completed'), ('failed', 'Failed'), ('outdated', 'Outdated')], default='new', max_length=20)),
                        ('created_at', models.DateTimeField(auto_now_add=True)),
                        ('processed_at', models.DateTimeField(blank=True, null=True)),
                        ('outdated_reasons', models.JSONField(blank=True, default=dict)),
                        ('error_code', models.CharField(choices=[('chunking_failed', 'Chunking Failed'), ('no_chunks_produced', 'No Chunks Produced'), ('embedding_failed', 'Embedding Failed'), ('embedder_auth', 'Embedder Auth'), ('embedder_rate_limit', 'Embedder Rate Limit'), ('unknown', 'Unknown'), ('none', 'None')], default='none', max_length=32)),
                        ('error_message', models.TextField(blank=True, null=True)),
                        ('indexed_chunk_strategy', models.CharField(blank=True, choices=[('token', 'Token'), ('character', 'Character'), ('markdown', 'Markdown'), ('json', 'Json'), ('html', 'Html'), ('csv', 'Csv')], max_length=20, null=True)),
                        ('indexed_chunk_size', models.PositiveIntegerField(blank=True, null=True)),
                        ('indexed_chunk_overlap', models.PositiveIntegerField(blank=True, null=True)),
                        ('indexed_additional_params', models.JSONField(blank=True, null=True)),
                        ('indexed_content_hash', models.CharField(blank=True, help_text='SHA-256 of the document content the last successful indexing read; knowledge writes it. An edit that brings the content back to it undoes the outdating.', max_length=64, null=True)),
                        ('document', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='naive_rag_document_config', to='knowledge.documentmetadata')),
                        ('naive_rag', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='naive_rag_configs', to='knowledge.naiverag')),
                    ],
                    options={
                        'db_table': 'tables_naiveragdocumentconfig',
                        'base_manager_name': 'all_objects',
                        'default_manager_name': 'objects',
                    },
                    managers=[
                        ('objects', django.db.models.manager.Manager()),
                        ('all_objects', django.db.models.manager.Manager()),
                    ],
                ),
                migrations.CreateModel(
                    name='NaiveRagChunk',
                    fields=[
                        ('active', models.BooleanField(db_default=True, default=True)),
                        ('soft_deleted_at', models.DateTimeField(blank=True, null=True)),
                        ('soft_delete_batch', models.UUIDField(blank=True, db_index=True, null=True)),
                        ('chunk_id', models.AutoField(primary_key=True, serialize=False)),
                        ('text', models.TextField()),
                        ('chunk_index', models.PositiveIntegerField(help_text='Order of this chunk in the document')),
                        ('token_count', models.PositiveIntegerField(blank=True, null=True)),
                        ('overlap_start_index', models.PositiveIntegerField(blank=True, null=True)),
                        ('overlap_end_index', models.PositiveIntegerField(blank=True, null=True)),
                        ('metadata', models.JSONField(default=dict, help_text='Chunk-specific metadata (page numbers, sections, etc.)')),
                        ('created_at', models.DateTimeField(auto_now_add=True)),
                        ('updated_at', models.DateTimeField(auto_now=True)),
                        ('naive_rag_document_config', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='chunks', to='knowledge.naiveragdocumentconfig')),
                    ],
                    options={
                        'db_table': 'tables_naiveragchunk',
                        'ordering': ['chunk_index'],
                        'base_manager_name': 'all_objects',
                        'default_manager_name': 'objects',
                    },
                    managers=[
                        ('objects', django.db.models.manager.Manager()),
                        ('all_objects', django.db.models.manager.Manager()),
                    ],
                ),
                migrations.CreateModel(
                    name='NaiveRagEmbedding',
                    fields=[
                        ('active', models.BooleanField(db_default=True, default=True)),
                        ('soft_deleted_at', models.DateTimeField(blank=True, null=True)),
                        ('soft_delete_batch', models.UUIDField(blank=True, db_index=True, null=True)),
                        ('embedding_id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                        ('vector', pgvector.django.vector.VectorField(blank=True, null=True)),
                        ('created_at', models.DateTimeField(auto_now_add=True)),
                        ('chunk', models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, related_name='embedding', to='knowledge.naiveragchunk')),
                        ('naive_rag_document_config', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='embeddings', to='knowledge.naiveragdocumentconfig')),
                    ],
                    options={
                        'db_table': 'tables_naiveragembedding',
                        'base_manager_name': 'all_objects',
                        'default_manager_name': 'objects',
                    },
                    managers=[
                        ('objects', django.db.models.manager.Manager()),
                        ('all_objects', django.db.models.manager.Manager()),
                    ],
                ),
                migrations.CreateModel(
                    name='NaiveRagPreviewChunk',
                    fields=[
                        ('active', models.BooleanField(db_default=True, default=True)),
                        ('soft_deleted_at', models.DateTimeField(blank=True, null=True)),
                        ('soft_delete_batch', models.UUIDField(blank=True, db_index=True, null=True)),
                        ('preview_chunk_id', models.AutoField(primary_key=True, serialize=False)),
                        ('text', models.TextField()),
                        ('chunk_index', models.PositiveIntegerField(help_text='Order of this chunk in the document')),
                        ('token_count', models.PositiveIntegerField(blank=True, null=True)),
                        ('overlap_start_index', models.PositiveIntegerField(blank=True, null=True)),
                        ('overlap_end_index', models.PositiveIntegerField(blank=True, null=True)),
                        ('metadata', models.JSONField(default=dict, help_text='Chunk-specific metadata (page numbers, sections, etc.)')),
                        ('created_at', models.DateTimeField(auto_now_add=True)),
                        ('naive_rag_document_config', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='preview_chunks', to='knowledge.naiveragdocumentconfig')),
                    ],
                    options={
                        'db_table': 'tables_naiveragpreviewchunk',
                        'ordering': ['chunk_index'],
                        'base_manager_name': 'all_objects',
                        'default_manager_name': 'objects',
                    },
                    managers=[
                        ('objects', django.db.models.manager.Manager()),
                        ('all_objects', django.db.models.manager.Manager()),
                    ],
                ),
                migrations.CreateModel(
                    name='SourceCollection',
                    fields=[
                        ('active', models.BooleanField(db_default=True, default=True)),
                        ('soft_deleted_at', models.DateTimeField(blank=True, null=True)),
                        ('soft_delete_batch', models.UUIDField(blank=True, db_index=True, null=True)),
                        ('collection_id', models.AutoField(primary_key=True, serialize=False)),
                        ('collection_name', models.CharField(blank=True, max_length=255)),
                        ('description', models.TextField(blank=True, default='', help_text="LLM-facing context describing this collection's contents. Appended to the description of every knowledge tool generated for this collection so agents know when to use it. Blank means no extra context is added.")),
                        ('collection_origin', models.CharField(choices=[('user', 'User'), ('node', 'Node'), ('tool', 'Tool')], default='user', max_length=20)),
                        ('status', models.CharField(choices=[('empty', 'Empty'), ('uploading', 'Uploading'), ('completed', 'Completed')], default='empty', max_length=20)),
                        ('created_at', models.DateTimeField(auto_now_add=True)),
                        ('updated_at', models.DateTimeField(auto_now=True)),
                        ('created_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                        ('org', models.ForeignKey(null=True, on_delete=django.db.models.deletion.CASCADE, related_name='%(app_label)s_%(class)s_set', to='rbac.organization')),
                    ],
                    options={
                        'db_table': 'tables_sourcecollection',
                        'abstract': False,
                        'base_manager_name': 'all_objects',
                        'default_manager_name': 'objects',
                    },
                    managers=[
                        ('objects', django.db.models.manager.Manager()),
                        ('all_objects', django.db.models.manager.Manager()),
                    ],
                ),
                migrations.AddField(
                    model_name='documentmetadata',
                    name='source_collection',
                    field=models.ForeignKey(null=True, on_delete=django.db.models.deletion.CASCADE, related_name='documents', to='knowledge.sourcecollection'),
                ),
                migrations.AddField(
                    model_name='baseragtype',
                    name='source_collection',
                    field=models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='rag_types', to='knowledge.sourcecollection'),
                ),
                migrations.CreateModel(
                    name='GraphRagDocument',
                    fields=[
                        ('active', models.BooleanField(db_default=True, default=True)),
                        ('soft_deleted_at', models.DateTimeField(blank=True, null=True)),
                        ('soft_delete_batch', models.UUIDField(blank=True, db_index=True, null=True)),
                        ('graph_rag_document_id', models.AutoField(primary_key=True, serialize=False)),
                        ('status', models.CharField(choices=[('new', 'New'), ('completed', 'Completed'), ('failed', 'Failed'), ('outdated', 'Outdated')], default='new', max_length=20)),
                        ('created_at', models.DateTimeField(auto_now_add=True)),
                        ('indexed_content_hash', models.CharField(blank=True, help_text='SHA-256 of the document content the last successful graph build read; knowledge writes it. An edit that brings the content back to it undoes the outdating.', max_length=64, null=True)),
                        ('document', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='graph_rag_links', to='knowledge.documentmetadata')),
                        ('graph_rag', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='graph_rag_documents', to='knowledge.graphrag')),
                    ],
                    options={
                        'db_table': 'graph_rag_document',
                        'base_manager_name': 'all_objects',
                        'default_manager_name': 'objects',
                        'constraints': [models.CheckConstraint(condition=models.Q(models.Q(('active', True), ('soft_deleted_at__isnull', True)), models.Q(('active', False), ('soft_deleted_at__isnull', False)), _connector='OR'), name='tables_graphragdocument_soft_delete_consistency'), models.UniqueConstraint(fields=('graph_rag', 'document'), name='unique_graph_rag_document')],
                    },
                    managers=[
                        ('objects', django.db.models.manager.Manager()),
                        ('all_objects', django.db.models.manager.Manager()),
                    ],
                ),
                migrations.AddConstraint(
                    model_name='graphrag',
                    constraint=models.CheckConstraint(condition=models.Q(models.Q(('active', True), ('soft_deleted_at__isnull', True)), models.Q(('active', False), ('soft_deleted_at__isnull', False)), _connector='OR'), name='tables_graphrag_soft_delete_consistency'),
                ),
                migrations.AddConstraint(
                    model_name='naiverag',
                    constraint=models.CheckConstraint(condition=models.Q(models.Q(('active', True), ('soft_deleted_at__isnull', True)), models.Q(('active', False), ('soft_deleted_at__isnull', False)), _connector='OR'), name='tables_naiverag_soft_delete_consistency'),
                ),
                migrations.AddIndex(
                    model_name='naiveragdocumentconfig',
                    index=models.Index(fields=['naive_rag', 'status'], name='tables_naiv_naive_r_f3bcf6_idx'),
                ),
                migrations.AddIndex(
                    model_name='naiveragdocumentconfig',
                    index=models.Index(fields=['document'], name='tables_naiv_documen_254ff9_idx'),
                ),
                migrations.AddConstraint(
                    model_name='naiveragdocumentconfig',
                    constraint=models.CheckConstraint(condition=models.Q(models.Q(('active', True), ('soft_deleted_at__isnull', True)), models.Q(('active', False), ('soft_deleted_at__isnull', False)), _connector='OR'), name='tables_naiveragdocumentconfig_soft_delete_consistency'),
                ),
                migrations.AddConstraint(
                    model_name='naiveragdocumentconfig',
                    constraint=models.UniqueConstraint(fields=('naive_rag', 'document'), name='unique_document_per_naive_rag'),
                ),
                migrations.AddIndex(
                    model_name='naiveragchunk',
                    index=models.Index(fields=['naive_rag_document_config', 'chunk_index'], name='tables_naiv_naive_r_343843_idx'),
                ),
                migrations.AddConstraint(
                    model_name='naiveragchunk',
                    constraint=models.CheckConstraint(condition=models.Q(models.Q(('active', True), ('soft_deleted_at__isnull', True)), models.Q(('active', False), ('soft_deleted_at__isnull', False)), _connector='OR'), name='tables_naiveragchunk_soft_delete_consistency'),
                ),
                migrations.AddConstraint(
                    model_name='naiveragchunk',
                    constraint=models.UniqueConstraint(fields=('naive_rag_document_config', 'chunk_index'), name='unique_chunk_index_per_naive_rag_document_config'),
                ),
                migrations.AddIndex(
                    model_name='naiveragembedding',
                    index=models.Index(fields=['naive_rag_document_config'], name='tables_naiv_naive_r_e7ad19_idx'),
                ),
                migrations.AddConstraint(
                    model_name='naiveragembedding',
                    constraint=models.CheckConstraint(condition=models.Q(models.Q(('active', True), ('soft_deleted_at__isnull', True)), models.Q(('active', False), ('soft_deleted_at__isnull', False)), _connector='OR'), name='tables_naiveragembedding_soft_delete_consistency'),
                ),
                migrations.AddIndex(
                    model_name='naiveragpreviewchunk',
                    index=models.Index(fields=['naive_rag_document_config', 'chunk_index'], name='tables_naiv_naive_r_202e85_idx'),
                ),
                migrations.AddConstraint(
                    model_name='naiveragpreviewchunk',
                    constraint=models.CheckConstraint(condition=models.Q(models.Q(('active', True), ('soft_deleted_at__isnull', True)), models.Q(('active', False), ('soft_deleted_at__isnull', False)), _connector='OR'), name='tables_naiveragpreviewchunk_soft_delete_consistency'),
                ),
                migrations.AddIndex(
                    model_name='sourcecollection',
                    index=models.Index(fields=['org'], name='tables_sour_org_id_3a2e10_idx'),
                ),
                migrations.AddConstraint(
                    model_name='sourcecollection',
                    constraint=models.CheckConstraint(condition=models.Q(models.Q(('active', True), ('soft_deleted_at__isnull', True)), models.Q(('active', False), ('soft_deleted_at__isnull', False)), _connector='OR'), name='tables_sourcecollection_soft_delete_consistency'),
                ),
                migrations.AddConstraint(
                    model_name='sourcecollection',
                    constraint=models.UniqueConstraint(condition=models.Q(('active', True)), fields=('org', 'collection_name'), name='unique_collection_name_per_org'),
                ),
                migrations.AddIndex(
                    model_name='documentmetadata',
                    index=models.Index(fields=['source_collection'], name='tables_docu_source__eec4f1_idx'),
                ),
                migrations.AddConstraint(
                    model_name='documentmetadata',
                    constraint=models.CheckConstraint(condition=models.Q(models.Q(('active', True), ('soft_deleted_at__isnull', True)), models.Q(('active', False), ('soft_deleted_at__isnull', False)), _connector='OR'), name='tables_documentmetadata_soft_delete_consistency'),
                ),
                migrations.AddConstraint(
                    model_name='baseragtype',
                    constraint=models.CheckConstraint(condition=models.Q(models.Q(('active', True), ('soft_deleted_at__isnull', True)), models.Q(('active', False), ('soft_deleted_at__isnull', False)), _connector='OR'), name='tables_baseragtype_soft_delete_consistency'),
                ),
            ],
            database_operations=[],
        ),
    ]
