import { StatusBadgeTone } from '@shared/components';
import { ApiKeyStatus } from '@shared/models';

/** A user's or an organization's status in its table. */
export type ActivationStatus = 'active' | 'deactivated';
/** The statuses the access tables show: a user's, an organization's or an API key's. */
export type AccessStatus = ActivationStatus | `${ApiKeyStatus}`;

const ACCESS_STATUS_TONES: Readonly<Record<AccessStatus, StatusBadgeTone>> = {
    active: 'success',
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
