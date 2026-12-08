import { SideSectionNavItem } from '@shared/components';

/**
 * The settings page's left menu, in the order shown. Each entry is a child route of `/profile/settings`. Icons are the
 * ones the app already shows for the same thing: the main menu (Settings, Flows), the flow editor's shortcuts button and
 * Python code.
 */
export const SETTINGS_SECTIONS: SideSectionNavItem[] = [
    { route: 'general', label: 'General', icon: 'settings' },
    { route: 'flow-editor', label: 'Flow editor', icon: 'flows' },
    { route: 'shortcuts', label: 'Shortcuts', icon: 'shortcut', iconSize: '0.8125rem' },
    { route: 'code', label: 'Code', icon: 'python' },
];
