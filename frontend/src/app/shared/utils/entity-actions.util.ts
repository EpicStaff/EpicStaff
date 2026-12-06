import type { ActionCode, ResourceCode } from '@shared/models';

import type { PermissionsService } from '../../services/auth/permissions.service';

/**
 * Whether the user may do `action` on this one item: its `entity_actions_allowed`, which the backend computes
 * from the item's own rule (a superadmin gets every action there). An item without the field (built or created
 * locally before the next load) falls back to the type-level permission. For per-item actions only: Create on
 * a new item is a type-level question, asked through `permissions.can()`.
 */
export function canOnEntity(
    item: { readonly entity_actions_allowed?: readonly ActionCode[] },
    action: ActionCode,
    permissions: Pick<PermissionsService, 'can'>,
    resourceCode: ResourceCode
): boolean {
    if (item.entity_actions_allowed === undefined) return permissions.can(resourceCode, action);
    return item.entity_actions_allowed.includes(action);
}

/**
 * Why a bulk action is refused on this selection: "You can't delete 2 of the selected items"; null when every
 * selected item allows it. Shown as the tooltip of the disabled bulk button.
 */
export function selectionDenialReason<T>(
    selected: readonly T[],
    isAllowed: (item: T) => boolean,
    verb: string
): string | null {
    const deniedCount = selected.filter((item) => !isAllowed(item)).length;
    return deniedCount === 0 ? null : `You can't ${verb} ${deniedCount} of the selected items`;
}
