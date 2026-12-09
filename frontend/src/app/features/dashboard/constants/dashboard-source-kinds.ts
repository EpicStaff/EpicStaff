export const DASHBOARD_SOURCE_KINDS: Record<string, { icon: string; label: string }> = {
    user: { icon: 'ti-user', label: 'User' },
    api_key_user: { icon: 'ti-key', label: 'API key' },
    api_key_system: { icon: 'ti-key', label: 'System API key' },
    plugin: { icon: 'ti-plug', label: 'Plugin' },
    trigger: { icon: 'ti-bolt', label: 'Trigger' },
    unknown: { icon: 'ti-help-circle', label: 'Unknown' },
};
