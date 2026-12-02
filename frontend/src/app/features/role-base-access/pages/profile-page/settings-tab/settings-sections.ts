import { SideSectionNavItem } from '@shared/components';

/**
 * The settings page's left menu, in the order shown. Each entry is a child route of `/profile/settings`. Icons are the
 * ones the app already shows for the same thing: the main menu (Settings, Flows, Agents, Virtual Environments), the AI
 * Models tab, the flow editor's shortcuts button, an agent's Collections and the realtime voice surface.
 */
export const SETTINGS_SECTIONS: SideSectionNavItem[] = [
    { route: 'general', label: 'General', icon: 'settings' },
    { route: 'flow-editor', label: 'Flow editor', icon: 'flows' },
    { route: 'shortcuts', label: 'Shortcuts', icon: 'shortcut', iconSize: '0.8125rem' },
    { route: 'llm', label: 'Default LLM config', icon: 'book' },
    { route: 'agents', label: 'Agents', icon: 'agents' },
    { route: 'knowledge', label: 'Knowledge', icon: 'knowledge-tab' },
    { route: 'voice', label: 'Voice', icon: 'microphone' },
    { route: 'code', label: 'Code', icon: 'python' },
];
