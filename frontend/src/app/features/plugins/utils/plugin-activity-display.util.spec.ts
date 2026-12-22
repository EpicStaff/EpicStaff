import { PluginActivityEvent } from '../models/plugin-activity.model';
import { buildPluginActivityEvent } from '../testing/plugin-fixtures';
import { pluginActivityActorText } from './plugin-activity-display.util';

describe('pluginActivityActorText', () => {
    it.each<[string, Partial<PluginActivityEvent>, string]>([
        ['the plugin acting for a person', {}, 'Weather (plugin) on behalf of ada@example.com'],
        ['the plugin alone', { on_behalf_of: null }, 'Weather (plugin)'],
        [
            'a SuperAdmin',
            {
                actor: { kind: 'superadmin', label: 'sam@example.com' },
                on_behalf_of: null,
                action: 'plugin_upgrade_started',
                detail: { from_version: '0.1.0', to_version: '0.1.1' },
            },
            'sam@example.com (SuperAdmin)',
        ],
        [
            'a person acting in their organization',
            {
                actor: { kind: 'member', label: 'olga@example.com' },
                on_behalf_of: null,
                action: 'grant_created',
                detail: {},
            },
            'olga@example.com',
        ],
        [
            'the platform',
            {
                actor: { kind: 'platform', label: 'Platform' },
                on_behalf_of: null,
                action: 'plugin_purge_started',
                detail: { reason: 'grace_period_over' },
            },
            'Platform',
        ],
        [
            'the platform updating automatically from the market source',
            {
                actor: { kind: 'platform', label: 'Platform' },
                on_behalf_of: null,
                action: 'plugin_upgrade_started',
                detail: { from_version: '0.1.0', to_version: '0.1.1', automatic: true, market_source: 'Acme market' },
            },
            'Platform (automatic)',
        ],
        [
            'the platform with automatic set to false',
            {
                actor: { kind: 'platform', label: 'Platform' },
                on_behalf_of: null,
                action: 'plugin_upgrade_cancelled',
                detail: { to_version: '0.1.1', automatic: false },
            },
            'Platform',
        ],
    ])('names %s', (_case, overrides, expected) => {
        expect(pluginActivityActorText(buildPluginActivityEvent(overrides))).toBe(expected);
    });
});
