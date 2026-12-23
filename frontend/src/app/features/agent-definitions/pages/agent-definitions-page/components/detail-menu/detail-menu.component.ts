import { Component, ElementRef, input, output, signal, viewChild } from '@angular/core';
import { MatTooltip } from '@angular/material/tooltip';
import { AppSvgIconComponent } from '@shared/components';

import { ExplorerContextMenuComponent } from '../explorer/explorer-context-menu/explorer-context-menu.component';
import { ExplorerMenuItem, ExplorerMenuPosition } from '../explorer/explorer-context-menu/explorer-menu.model';
import { menuPositionFromClick } from '../explorer/explorer-menu.util';

/** The ⋮ at the top of an open agent or tool: the explorer's menu, with the items of the row it was opened from. */
@Component({
    selector: 'app-detail-menu',
    imports: [AppSvgIconComponent, ExplorerContextMenuComponent, MatTooltip],
    templateUrl: './detail-menu.component.html',
    styleUrls: ['./detail-menu.component.scss'],
})
export class DetailMenuComponent {
    readonly items = input.required<ExplorerMenuItem[]>();
    readonly disabled = input<boolean>(false);
    readonly action = output<{ action: string; trigger: HTMLElement }>();

    private readonly trigger = viewChild<ElementRef<HTMLButtonElement>>('trigger');

    /** Where the open menu is drawn; null while it is closed. */
    protected readonly position = signal<ExplorerMenuPosition | null>(null);

    protected open(event: MouseEvent): void {
        this.position.set(menuPositionFromClick(event));
    }

    /** Focus goes back to the ⋮ first, so a dialog the action opens returns it there. */
    protected close(): void {
        this.trigger()?.nativeElement.focus();
        this.position.set(null);
    }

    protected onAction(action: string): void {
        const trigger = this.trigger()?.nativeElement;
        this.close();
        if (trigger) this.action.emit({ action, trigger });
    }
}
