import { CdkTrapFocus } from '@angular/cdk/a11y';
import { ConnectedPosition, OverlayModule } from '@angular/cdk/overlay';
import { Component, input, output, signal } from '@angular/core';
import { MatTooltipModule } from '@angular/material/tooltip';
import { AppSvgIconComponent } from '@shared/components';

/** One entry of an actions menu: what it says, and the value it hands back when picked. */
export interface ActionsMenuItem<Value extends string = string> {
    label: string;
    value: Value;
}

/**
 * A button that opens a list of actions, as the Tools list has them: `card` is the ⋮ button of a card, `bulk` the
 * "Bulk Actions" button of a list. Shows nothing when there is no action to offer.
 */
@Component({
    selector: 'app-actions-menu',
    imports: [OverlayModule, CdkTrapFocus, MatTooltipModule, AppSvgIconComponent],
    templateUrl: './actions-menu.component.html',
    styleUrls: ['./actions-menu.component.scss'],
})
export class ActionsMenuComponent<Value extends string = string> {
    readonly kind = input<'card' | 'bulk'>('card');
    readonly items = input.required<ActionsMenuItem<Value>[]>();

    readonly itemSelected = output<Value>();

    protected readonly open = signal(false);
    protected readonly positions: ConnectedPosition[] = [
        { originX: 'end', originY: 'bottom', overlayX: 'end', overlayY: 'top', offsetY: 6 },
        { originX: 'end', originY: 'top', overlayX: 'end', overlayY: 'bottom', offsetY: -6 },
    ];

    protected toggle(): void {
        this.open.update((open) => !open);
    }

    protected close(): void {
        this.open.set(false);
    }

    protected pick(item: ActionsMenuItem<Value>): void {
        this.close();
        this.itemSelected.emit(item.value);
    }
}
