from ai_models.models import DefaultModels, EmbeddingModel, LLMConfig, LLMModel, Provider
from django.contrib import admin

admin.site.register(Provider)
admin.site.register(LLMModel)
admin.site.register(EmbeddingModel)
admin.site.register(LLMConfig)

# Default configs
admin.site.register(DefaultModels)
