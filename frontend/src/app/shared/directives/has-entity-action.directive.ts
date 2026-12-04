import { computed, Directive, effect, inject, input, TemplateRef, ViewContainerRef } from '@angular/core';
import { ActionCode, ResourceCode } from '@shared/models';

import { PermissionsService } from '../../services/auth/permissions.service';
import { canOnEntity } from '../utils/entity-actions.util';

/**
 * Renders its template only when the user may do the action on this one item (`canOnEntity`):
 * `*appHasEntityAction="[flow, ActionCode.Update, ResourceCode.Flows]"`. The resource type is the
 * fallback for an item loaded without its own actions.
 */
@Directive({
    selector: '[appHasEntityAction]',
})
export class HasEntityActionDirective {
    readonly appHasEntityAction =
        input.required<[item: { readonly entity_actions_allowed?: readonly ActionCode[] }, ActionCode, ResourceCode]>();

    private readonly allowed = computed(() => {
        const [item, action, resourceCode] = this.appHasEntityAction();
        return canOnEntity(item, action, this.permissions, resourceCode);
    });

    private readonly templateRef = inject(TemplateRef<unknown>);
    private readonly viewContainer = inject(ViewContainerRef);
    private readonly permissions = inject(PermissionsService);

    constructor() {
        effect(() => {
            const allowed = this.allowed();
            if (allowed && this.viewContainer.length === 0) {
                this.viewContainer.createEmbeddedView(this.templateRef);
            } else if (!allowed) {
                this.viewContainer.clear();
            }
        });
    }
}
