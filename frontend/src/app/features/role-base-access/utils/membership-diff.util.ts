import { FullMembership } from '@shared/models';

import { MembershipChanges } from '../models/membership-changes.model';
import { OrgAssignment } from '../models/org-assignment.model';

/**
 * The changes that turn `existing` into `assignments`. A membership is removed only when its organization was a row
 * the editor showed (`shownOrgIds`): an organization the editor never showed was not unticked.
 */
export function diffMemberships(
    existing: FullMembership[],
    assignments: OrgAssignment[],
    shownOrgIds: ReadonlySet<number>
): MembershipChanges {
    const membershipByOrgId = new Map(existing.map((membership) => [membership.organization.id, membership]));
    const assignedOrgIds = new Set(assignments.map((assignment) => assignment.orgId));
    const changes: MembershipChanges = { toCreate: [], toChangeRole: [], membershipIdsToRemove: [] };

    for (const assignment of assignments) {
        const membership = membershipByOrgId.get(assignment.orgId);
        if (!membership) {
            changes.toCreate.push(assignment);
        } else if (membership.role.id !== assignment.roleId) {
            changes.toChangeRole.push({ membershipId: membership.id, roleId: assignment.roleId });
        }
    }

    for (const membership of existing) {
        const orgId = membership.organization.id;
        if (shownOrgIds.has(orgId) && !assignedOrgIds.has(orgId)) {
            changes.membershipIdsToRemove.push(membership.id);
        }
    }

    return changes;
}
