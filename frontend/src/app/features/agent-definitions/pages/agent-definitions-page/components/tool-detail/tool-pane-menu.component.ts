import { ConnectedPosition, OverlayModule } from '@angular/cdk/overlay';
import { Component, computed, ElementRef, inject, input, signal, viewChild } from '@angular/core';
import { MatTooltip } from '@angular/material/tooltip';
import { AppSvgIconComponent } from '@shared/components';
import { LABELS_STORE } from '@shared/services';

import {
    ToolCardMenuAction,
    ToolKind,
} from '../../../../../tools/pages/tools-list-page/components/tool-card/tool-card.model';
import { ToolCardMenuComponent } from '../../../../../tools/pages/tools-list-page/components/tool-card/tool-card-menu.component';
import { ToolsLabelsStorageService } from '../../../../../tools/services/tools-labels-storage.service';
import { ExplorerToolActionsService, ExplorerToolDto } from '../../../../services/explorer-tool-actions.service';

/**
 * The tool pane's ⋮ menu: the Tools page's tool card menu (`ToolCardMenuComponent`); its actions run through
 * `ExplorerToolActionsService`, shared with the explorer's tool rows.
 */
@Component({
    selector: 'app-tool-pane-menu',
    imports: [AppSvgIconComponent, MatTooltip, OverlayModule, ToolCardMenuComponent],
    templateUrl: './tool-pane-menu.component.html',
    styleUrls: ['./tool-pane-menu.component.scss'],
    providers: [{ provide: LABELS_STORE, useExisting: ToolsLabelsStorageService }],
})
export class ToolPaneMenuComponent {
    readonly kind = input.required<ToolKind>();
    readonly tool = input.required<ExplorerToolDto>();
    readonly builtIn = input<boolean>(false);
    readonly copyBlockedReason = input<string | null>(null);

    private readonly trigger = viewChild.required<ElementRef<HTMLButtonElement>>('trigger');

    protected readonly open = signal<boolean>(false);
    private readonly labelsOpen = signal<boolean>(false);

    protected readonly duplicateLabel = computed(() => (this.builtIn() ? 'Create Editable Copy' : 'Make Copy'));
    protected readonly positions: ConnectedPosition[] = [
        { originX: 'end', originY: 'bottom', overlayX: 'end', overlayY: 'top', offsetY: 4 },
        { originX: 'end', originY: 'top', overlayX: 'end', overlayY: 'bottom', offsetY: -4 },
    ];

    private readonly actions = inject(ExplorerToolActionsService);

    protected toggle(): void {
        this.open.update((open) => !open);
    }

    protected close(): void {
        this.open.set(false);
    }

    protected onOutsideClick(): void {
        if (!this.labelsOpen()) this.close();
    }

    protected onLabelsOpenChange(open: boolean): void {
        this.labelsOpen.set(open);
    }

    protected onAction(action: ToolCardMenuAction): void {
        // Off the menu item first: a dialog the action opens returns the focus to what had it, and the item goes away.
        const trigger = this.trigger().nativeElement;
        trigger.focus();
        this.close();
        this.actions.run(this.kind(), this.tool(), action, trigger);
    }

    protected onLabelsChanged(labelIds: number[]): void {
        this.close();
        this.actions.patchLabels(this.kind(), this.tool(), labelIds);
    }
}
