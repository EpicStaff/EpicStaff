import { CdkTrapFocus } from '@angular/cdk/a11y';
import { Component, input, model, output } from '@angular/core';
import { MatTooltip } from '@angular/material/tooltip';
import { AppSvgIconComponent } from '@shared/components';

export interface LabelPopoverTab {
    readonly id: string;
    readonly label: string;
    /** Marks the tab with the accent dot: it has a selection. */
    readonly active?: boolean;
}

/**
 * The label popover's frame (Figma: label filter and label picker): "Search label..." with a "+" that creates a
 * label, underline tabs when there is more than one, the projected list, and a footer projected with
 * `[labelPopoverFooter]`. Takes the focus as it opens.
 */
@Component({
    selector: 'app-label-popover-shell',
    imports: [AppSvgIconComponent, CdkTrapFocus, MatTooltip],
    templateUrl: './label-popover-shell.component.html',
    styleUrls: ['./label-popover-shell.component.scss'],
})
export class LabelPopoverShellComponent {
    readonly ariaLabel = input.required<string>();
    readonly tabs = input<readonly LabelPopoverTab[]>([]);
    /** Shows the "+" next to the search. */
    readonly canCreate = input<boolean>(false);
    readonly activeTab = model<string>('');
    readonly create = output<void>();

    readonly search = model<string>('');

    protected onSearch(event: Event): void {
        this.search.set((event.target as HTMLInputElement).value);
    }
}
