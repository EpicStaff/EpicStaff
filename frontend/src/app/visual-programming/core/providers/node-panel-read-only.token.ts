import { InjectionToken, Signal } from '@angular/core';

/**
 * Whether the node an open panel edits may not be changed (`FlowReadOnlyService.isNodeReadOnly`): a read-only editor,
 * a trigger node without Run on the flow, or a node locked by its files. The node panel shell provides it to the panel
 * it renders, so editing controls inside follow the node and not only the flow; it is absent outside a shell.
 */
export const NODE_PANEL_READ_ONLY = new InjectionToken<Signal<boolean>>('NODE_PANEL_READ_ONLY');
