import { StatusBadgeTone } from '@shared/components';
import { ApiKeyStatus } from '@shared/models';

/** A user's status in the users table. */
export type UserAccessStatus = 'online' | 'invited' | 'offline';
/** An organization's status in the organizations table. */
export type OrganizationAccessStatus = 'active' | 'deactivated';
/** The statuses the access tables show: a user's, an organization's or an API key's. */
export type AccessStatus = UserAccessStatus | OrganizationAccessStatus | `${ApiKeyStatus}`;

const ACCESS_STATUS_TONES: Readonly<Record<AccessStatus, StatusBadgeTone>> = {
    online: 'success',
    active: 'success',
    invited: 'warning',
    offline: 'neutral',
    deactivated: 'neutral',
    expired: 'neutral',
    revoked: 'neutral',
};

/**
 * The status chip colour of a user's, an organization's or an API key's status. The table rows are untyped, so a
 * status the backend added later still gets neutral.
 */
export function accessStatusTone(status: AccessStatus): StatusBadgeTone {
    return ACCESS_STATUS_TONES[status] ?? 'neutral';
}
