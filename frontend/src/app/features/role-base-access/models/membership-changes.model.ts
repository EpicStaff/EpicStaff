import { OrgAssignment } from './org-assignment.model';

export interface MembershipRoleChange {
    membershipId: number;
    roleId: number;
}

/** The membership requests that bring one user's memberships in line with an edit. */
export interface MembershipChanges {
    toCreate: OrgAssignment[];
    toChangeRole: MembershipRoleChange[];
    membershipIdsToRemove: number[];
}
