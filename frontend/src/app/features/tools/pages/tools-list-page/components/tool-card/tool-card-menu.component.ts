import { CdkTrapFocus } from '@angular/cdk/a11y';
import { ConnectedPosition } from '@angular/cdk/overlay';
import { ChangeDetectionStrategy, Component, effect, input, output, viewChild } from '@angular/core';
import { MatTooltipModule } from '@angular/material/tooltip';
import { LabelDropdownComponent } from '@shared/components';
import { HasPermissionDirective } from '@shared/directives';
import { ActionCode, ResourceCode } from '@shared/models';

import { ToolCardMenuAction } from './tool-card.model';

@Component({
    selector: 'app-tool-card-menu',
    imports: [CdkTrapFocus, LabelDropdownComponent, HasPermissionDirective, MatTooltipModule],
    templateUrl: './tool-card-menu.component.html',
    styleUrls: ['./tool-card-menu.component.scss'],
    changeDetection: ChangeDetectionStrategy.OnPush,
})
export class ToolCardMenuComponent {
    /** Labels currently assigned to the tool this menu belongs to. */
    public readonly toolLabelIds = input<number[]>([]);
    public readonly isBuiltIn = input<boolean>(false);
    /** Shown on Duplicate, which then does nothing; Duplicate stays focusable so the reason can be read. */
    public readonly copyBlockedReason = input<string | undefined>();
    /** The Duplicate item's text; the Agents page tool pane calls it "Create Editable Copy" on a built-in tool. */
    public readonly duplicateLabel = input<string>('Duplicate');
    /** "Manage labels"; the Agents page tool pane hides it (labels are edited in its header there). */
    public readonly showManageLabels = input<boolean>(true);

    public readonly actionSelected = output<ToolCardMenuAction>();
    public readonly labelsChanged = output<number[]>();
    public readonly labelsOpenChange = output<boolean>();

    protected readonly labelsPositions: ConnectedPosition[] = [
        { originX: 'end', originY: 'top', overlayX: 'start', overlayY: 'top', offsetX: 6 },
        { originX: 'start', originY: 'top', overlayX: 'end', overlayY: 'top', offsetX: -6 },
    ];

    private readonly labelsDropdown = viewChild.required(LabelDropdownComponent);

    constructor() {
        effect(() => {
            this.labelsOpenChange.emit(this.labelsDropdown().isOpen());
        });
    }

    public onSelect(action: ToolCardMenuAction): void {
        if (action === 'duplicate' && this.copyBlockedReason()) return;
        this.actionSelected.emit(action);
    }

    public onLabelsChanged(ids: number[]): void {
        this.labelsChanged.emit(ids);
    }

    protected readonly ActionCode = ActionCode;
    protected readonly ResourceCode = ResourceCode;
}
