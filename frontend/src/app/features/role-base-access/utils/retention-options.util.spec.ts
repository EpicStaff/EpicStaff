import { OrganizationRetention, OrganizationRetentionUpdate, RetentionPolicy, RetentionRule } from '@shared/models';

import {
    buildRetentionItems,
    buildRetentionUpdate,
    findRetentionLowerings,
    RetentionLowering,
} from './retention-options.util';

const POLICY: RetentionPolicy = {
    sessions: { default_days: 30, max_days: null, min_days: null, allowed: [30, 90, 180, 365, 0] },
    conversations: { default_days: 90, max_days: 180, min_days: null, allowed: [30, 90, 180] },
    audit: { default_days: 0, max_days: null, min_days: null, allowed: [30, 90, 180, 365, 0] },
};

function retention(overrides: Partial<OrganizationRetention> = {}): OrganizationRetention {
    return {
        org_id: 5,
        sessions_days: 90,
        sessions_effective_days: 90,
        conversations_days: null,
        conversations_effective_days: 90,
        audit_days: null,
        audit_effective_days: 0,
        timezone: null,
        effective_timezone: 'UTC',
        default_timezone: 'UTC',
        updated_at: null,
        updated_by: null,
        retention_policy: POLICY,
        dashboard_refresh_minutes: null,
        dashboard_refresh_daily_at: null,
        dashboard_refresh_policy: { default_minutes: 60, min_minutes: 15, max_minutes: 1440 },
        ...overrides,
    };
}

describe('findRetentionLowerings', () => {
    it.each<[string, Partial<OrganizationRetention>, OrganizationRetentionUpdate, RetentionLowering[]]>([
        [
            'warns when "Use default" lowers the value, not for the cap already applied nor for audit',
            { conversations_days: 365, conversations_effective_days: 180 },
            { sessions_days: null, conversations_days: 180, audit_days: 30 },
            [{ type: 'sessions', newEffectiveDays: 30 }],
        ],
        [
            'warns when a finite value replaces unlimited, not when unlimited replaces a finite value',
            { sessions_days: 0, sessions_effective_days: 0 },
            { sessions_days: 365, conversations_days: 0 },
            [{ type: 'sessions', newEffectiveDays: 365 }],
        ],
    ])('%s', (_case, current, update, expected) => {
        expect(findRetentionLowerings(retention(current), update)).toEqual(expected);
    });
});

describe('buildRetentionUpdate', () => {
    it('sends only the changed types, with "Use default" as null', () => {
        expect(
            buildRetentionUpdate(retention(), {
                sessions_days: 'default',
                conversations_days: 'default',
                audit_days: 30,
            })
        ).toEqual({ sessions_days: null, audit_days: 30 });
    });

    it('sends nothing when a stored value equal to the default is left on the default option', () => {
        expect(
            buildRetentionUpdate(retention({ sessions_days: 30, sessions_effective_days: 30 }), {
                sessions_days: 'default',
                conversations_days: 'default',
                audit_days: 'default',
            })
        ).toBeNull();
    });
});

describe('buildRetentionItems', () => {
    it.each<[string, RetentionRule, Partial<OrganizationRetention>, number]>([
        [
            'a stored value above the cap',
            { default_days: 90, max_days: 180, min_days: null, allowed: [30, 90, 180] },
            { conversations_days: 365, conversations_effective_days: 180 },
            365,
        ],
        [
            'a stored unlimited value under a cap',
            { default_days: 90, max_days: 180, min_days: null, allowed: [30, 90, 180] },
            { conversations_days: 0, conversations_effective_days: 180 },
            0,
        ],
        [
            'a stored value below the floor',
            { default_days: 180, max_days: null, min_days: 90, allowed: [90, 180, 365, 0] },
            { conversations_days: 30, conversations_effective_days: 90 },
            30,
        ],
    ])('keeps %s selectable so the stored setting is not lost', (_case, rule, stored, value) => {
        const items = buildRetentionItems(
            retention({ ...stored, retention_policy: { ...POLICY, conversations: rule } }),
            'conversations'
        );

        expect(items.map((item) => item.value)).toContain(value);
    });
});
