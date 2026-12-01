import { FullMembership } from '@shared/models';

import { MembershipChanges } from '../models/membership-changes.model';
import { OrgAssignment } from '../models/org-assignment.model';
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

const NO_CHANGES: MembershipChanges = { toCreate: [], toChangeRole: [], membershipIdsToRemove: [] };

describe('diffMemberships', () => {
    it.each<[string, FullMembership[], OrgAssignment[], number[], MembershipChanges]>([
        [
            'nothing changed sends nothing',
            [membership(100, 10, MEMBER)],
            [{ orgId: 10, roleId: MEMBER }],
            [10],
            NO_CHANGES,
        ],
        [
            'an organization that was not shown keeps its membership',
            [membership(100, 10, MEMBER), membership(200, 20, ADMIN)],
            [{ orgId: 10, roleId: MEMBER }],
            [10],
            NO_CHANGES,
        ],
        ['nothing shown removes nothing', [membership(100, 10, MEMBER)], [], [], NO_CHANGES],
        [
            'an unticked shown organization is removed',
            [membership(100, 10, MEMBER), membership(200, 20, ADMIN)],
            [{ orgId: 10, roleId: MEMBER }],
            [10, 20],
            { ...NO_CHANGES, membershipIdsToRemove: [200] },
        ],
        [
            'a new role in a shown organization changes the role',
            [membership(100, 10, MEMBER)],
            [{ orgId: 10, roleId: ADMIN }],
            [10],
            { ...NO_CHANGES, toChangeRole: [{ membershipId: 100, roleId: ADMIN }] },
        ],
        [
            'a newly ticked organization is created',
            [],
            [{ orgId: 30, roleId: MEMBER }],
            [30],
            { ...NO_CHANGES, toCreate: [{ orgId: 30, roleId: MEMBER }] },
        ],
    ])('%s', (_case, existing, assignments, shownOrgIds, expected) => {
        expect(diffMemberships(existing, assignments, new Set(shownOrgIds))).toEqual(expected);
    });
});
