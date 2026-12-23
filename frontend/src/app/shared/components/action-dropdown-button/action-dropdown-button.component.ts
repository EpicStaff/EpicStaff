import { _IdGenerator, CdkTrapFocus } from '@angular/cdk/a11y';
import { hasModifierKey } from '@angular/cdk/keycodes';
import { OverlayModule } from '@angular/cdk/overlay';
import { DOCUMENT } from '@angular/common';
import {
    afterNextRender,
    ChangeDetectionStrategy,
    Component,
    ElementRef,
    inject,
    Injector,
    input,
    output,
    signal,
    viewChild,
} from '@angular/core';
import { MatTooltipModule } from '@angular/material/tooltip';
import { isFocusWithinOrLost } from '@shared/utils';

import { LinkOverlayToModalDialogDirective } from '../../directives/link-overlay-to-modal-dialog.directive';
import { AppSvgIconComponent } from '../app-svg-icon/app-svg-icon.component';

export interface ActionDropdownItem {
    label: string;
    value: string;
}

@Component({
    selector: 'app-action-dropdown-button',
    imports: [OverlayModule, CdkTrapFocus, LinkOverlayToModalDialogDirective, AppSvgIconComponent, MatTooltipModule],
    templateUrl: './action-dropdown-button.component.html',
    styleUrls: ['./action-dropdown-button.component.scss'],
    changeDetection: ChangeDetectionStrategy.OnPush,
    host: {
        '[class.small]': "mod() === 'small'",
    },
})
export class ActionDropdownButtonComponent {
    label = input.required<string>();
    /** `small`: 28px tall, 12px label, 28x28 chevron. */
    mod = input<'default' | 'small'>('default');
    leftIcon = input<string | undefined>(undefined);
    items = input.required<ActionDropdownItem[]>();
    disabled = input<boolean>(false);
    loading = input<boolean>(false);
    panelWidth = input<number>(160);
    buttonWidth = input<number | null>(160);

    mainClick = output<void>();
    itemClick = output<ActionDropdownItem>();

    private readonly chevron = viewChild.required<ElementRef<HTMLButtonElement>>('chevron');
    private readonly panelFocusTrap = viewChild(CdkTrapFocus);
    private readonly popupList = viewChild<ElementRef<HTMLElement>>('popupList');

    protected isOpen = signal(false);
    protected readonly panelId = inject(_IdGenerator).getId('action-dropdown-panel-');

    private readonly injector = inject(Injector);
    private readonly document = inject(DOCUMENT);

    protected toggle(event: Event): void {
        event.stopPropagation();
        this.isOpen.update((v) => !v);
    }

    protected close(): void {
        this.isOpen.set(false);
    }

    protected onMainClick(): void {
        this.close();
        this.mainClick.emit();
    }

    protected onItemClick(item: ActionDropdownItem): void {
        this.closeToChevron();
        this.itemClick.emit(item);
    }

    /** Runs once the panel is in the overlay; the focus trap inside it exists only after that render. */
    protected focusFirstItem(): void {
        afterNextRender(() => this.panelFocusTrap()?.focusTrap.focusInitialElement(), { injector: this.injector });
    }

    /** The CDK closes the panel on Escape itself; the focus is inside it then and would fall to the page. */
    protected onPanelKeydown(event: KeyboardEvent): void {
        if (event.key !== 'Escape' || hasModifierKey(event)) return;
        this.returnFocusToChevron();
    }

    /** A click outside lands on the backdrop, which takes the focus to the page; it goes back to the chevron. */
    protected onBackdropClick(): void {
        this.closeToChevron();
    }

    private closeToChevron(): void {
        this.returnFocusToChevron();
        this.close();
    }

    /** Only when the focus is inside the panel or already fell to the page; focus the user put elsewhere stays. */
    private returnFocusToChevron(): void {
        if (isFocusWithinOrLost(this.document, this.popupList()?.nativeElement)) this.chevron().nativeElement.focus();
    }
}
