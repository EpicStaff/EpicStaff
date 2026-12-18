import { ActionCode, ResourceCode } from '@shared/models';

import { PermissionsService } from '../../../services/auth/permissions.service';
import { ExampleFlowListItem } from '../models/example-flow.model';

export const SAVE_EXAMPLE_NEEDS_CREATE = "You don't have permission to create flows.";
export const SAVE_EXAMPLE_NEEDS_USE =
    'Saving this example needs permission to use flows, because it contains trigger nodes.';

/**
 * Why the user may not save this example as a flow, for the tooltip of a disabled "Save as flow" (on a card and in the
 * canvas header); null when they may. The create refusal wins when both permissions are missing.
 */
export function exampleSaveRefusal(
    permissions: PermissionsService,
    example: Pick<ExampleFlowListItem, 'has_trigger_nodes'>
): string | null {
    if (!permissions.can(ResourceCode.Flows, ActionCode.Create)) return SAVE_EXAMPLE_NEEDS_CREATE;
    if (example.has_trigger_nodes && !permissions.can(ResourceCode.Flows, ActionCode.Use)) {
        return SAVE_EXAMPLE_NEEDS_USE;
    }
    return null;
}
