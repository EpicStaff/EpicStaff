import { Component, computed, input } from '@angular/core';
import { MatTooltip } from '@angular/material/tooltip';

import { hiddenReferenceReason } from '../../utils/hidden-reference.util';
import { AppSvgIconComponent } from '../app-svg-icon/app-svg-icon.component';

/** The lock next to an item the user can't see and that is shown by its name only; `kind` names it ("flow"). */
@Component({
    selector: 'app-hidden-item-lock',
    imports: [AppSvgIconComponent, MatTooltip],
    template: `
        <app-svg-icon
            icon="lock"
            size="14px"
            role="img"
            [attr.aria-label]="reason()"
            [matTooltip]="reason()"
        />
    `,
    styles: `
        :host {
            display: inline-flex;
            flex-shrink: 0;
            align-items: center;
            color: var(--color-ks-transparent-text-60);
        }
    `,
})
export class HiddenItemLockComponent {
    readonly kind = input.required<string>();

    protected readonly reason = computed(() => hiddenReferenceReason(this.kind()));
}
