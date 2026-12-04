import { FullMembership } from '@shared/models';

import { diffMemberships } from './membership-diff.util';

const MEMBER = 1;
const ADMIN = 2;

/** Membership `id` in organization `orgId` with role `roleId`. */
function membership(id: number, orgId: number, roleId: number): FullMembership {
    return {
        id,
        organization: { id: orgId, name: `Org ${orgId}` },
        role: { id: roleId, name: `Role ${roleId}` },
        joined_at: '2026-01-01T00:00:00Z',
    };
}

describe('diffMemberships', () => {
    it('creates ticked, re-roles changed and removes unticked shown memberships, keeping unshown ones', () => {
        const existing = [
            membership(100, 10, MEMBER), // role changed
            membership(200, 20, ADMIN), // shown and unticked
            membership(400, 40, MEMBER), // never shown
            membership(500, 50, MEMBER), // unchanged
        ];
        const assignments = [
            { orgId: 10, roleId: ADMIN },
            { orgId: 30, roleId: MEMBER },
            { orgId: 50, roleId: MEMBER },
        ];

        expect(diffMemberships(existing, assignments, new Set([10, 20, 30, 50]))).toEqual({
            toCreate: [{ orgId: 30, roleId: MEMBER }],
            toChangeRole: [{ membershipId: 100, roleId: ADMIN }],
            membershipIdsToRemove: [200],
        });
    });
});
