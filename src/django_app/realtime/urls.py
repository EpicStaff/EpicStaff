from django.urls import include, path
from rest_framework.routers import DefaultRouter

from realtime.views import (
    ConversationRecordingViewSet,
    ElevenLabsRealtimeConfigViewSet,
    GeminiRealtimeConfigViewSet,
    InitRealtimeAPIView,
    OpenAIRealtimeConfigViewSet,
    RealtimeAgentChatViewSet,
    RealtimeAgentDefinitionViewSet,
    RealtimeChannelViewSet,
    RealtimeSessionItemViewSet,
    RealtimeVoicesView,
    TwilioChannelViewSet,
    TwilioConfigureWebhookView,
)

router = DefaultRouter()
router.register(r"realtime-session-items", RealtimeSessionItemViewSet)
router.register(r"realtime-agent-definitions", RealtimeAgentDefinitionViewSet)
router.register(r"realtime-agent-chats", RealtimeAgentChatViewSet)
router.register(r"openai-realtime-configs", OpenAIRealtimeConfigViewSet)
router.register(r"elevenlabs-realtime-configs", ElevenLabsRealtimeConfigViewSet)
router.register(r"gemini-realtime-configs", GeminiRealtimeConfigViewSet)
router.register(r"realtime-channels", RealtimeChannelViewSet)
router.register(r"twilio-channels", TwilioChannelViewSet)
router.register(r"conversation-recordings", ConversationRecordingViewSet)

urlpatterns = [
    path("", include(router.urls)),
    path("init-realtime/", InitRealtimeAPIView.as_view(), name="init-realtime"),
    path("realtime-voices/", RealtimeVoicesView.as_view(), name="realtime-voices"),
    path(
        "twilio/configure-webhook/",
        TwilioConfigureWebhookView.as_view(),
        name="twilio-configure-webhook",
    ),
]
