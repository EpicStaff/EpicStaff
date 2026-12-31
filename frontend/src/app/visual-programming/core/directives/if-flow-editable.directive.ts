import { Directive, effect, inject, TemplateRef, ViewContainerRef } from '@angular/core';

import { FlowReadOnlyService } from '../../services/flow-readonly.service';
import { NODE_PANEL_READ_ONLY } from '../providers/node-panel-read-only.token';

/**
 * Renders the element only while this editor may change the flow: not for a user without
 * Flows:Update, and not in a version preview. Use it for editing controls inside the editor
 * instead of a plain Flows:Update permission check, which misses the preview.
 * Inside a node panel it also follows the node (`NODE_PANEL_READ_ONLY`): a node that may not be changed, such as one
 * locked by its files, shows no editing control.
 */
@Directive({
    selector: '[appIfFlowEditable]',
})
export class IfFlowEditableDirective {
    private readonly templateRef = inject(TemplateRef<unknown>);
    private readonly viewContainerRef = inject(ViewContainerRef);
    private readonly flowReadOnly = inject(FlowReadOnlyService);
    private readonly nodePanelReadOnly = inject(NODE_PANEL_READ_ONLY, { optional: true });

    constructor() {
        effect(() => {
            this.viewContainerRef.clear();
            if (!this.flowReadOnly.isReadOnly() && !this.nodePanelReadOnly?.()) {
                this.viewContainerRef.createEmbeddedView(this.templateRef);
            }
        });
    }
}
