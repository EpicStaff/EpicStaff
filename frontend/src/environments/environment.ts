export const environment = {
    production: false,
    apiUrl: '/api/',
    realtimeApiUrl: '/realtime/',
    auditorUrl: '/auditor/',
    // On by default so `ng serve` shows the Chats and Audit pages; they need the chat and auditor compose profiles running.
    isChatEnabled: true,
    chatApiUrl: '/chat/',
    // On by default so `ng serve` shows the voice pages; they need the realtime compose profile running.
    isRealtimeEnabled: true,
    isSessionAuditEnabled: true,
    isUserAuditEnabled: true,
    // Needs PLUGINS_ENABLED on the backend and nginx (plugin hosts named by PLUGINS_HOST_TEMPLATE).
    isPluginsEnabled: false,
    isDashboardEnabled: true,
};
