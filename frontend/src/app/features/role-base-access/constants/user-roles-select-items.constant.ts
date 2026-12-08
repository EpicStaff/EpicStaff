import { SelectItem } from '@shared/components';
import { UserRole } from '@shared/models';

export const USER_ROLES: SelectItem[] = [
    {
        name: 'Organization Admin',
        value: UserRole.ORG_ADMIN,
    },
    {
        name: 'Editor',
        value: UserRole.MEMBER,
    },
    {
        name: 'Viewer',
        value: UserRole.VIEWER,
    },
];
