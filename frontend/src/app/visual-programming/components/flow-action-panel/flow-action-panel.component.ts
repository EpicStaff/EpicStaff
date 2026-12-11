import { ChangeDetectionStrategy, Component, inject, output } from '@angular/core';
import { MatTooltipModule } from '@angular/material/tooltip';
import { AppSvgIconComponent } from '@shared/components';

import { CreateFlowTourActions } from '../../../features/create-flow-tour/create-flow-tour-actions.service';
import { UndoRedoService } from '../../services/undo-redo.service';

@Component({
    selector: 'app-flow-action-panel',
    imports: [AppSvgIconComponent, MatTooltipModule],
    templateUrl: './flow-action-panel.component.html',
    changeDetection: ChangeDetectionStrategy.Eager,
    styleUrls: ['./flow-action-panel.component.scss'],
})
export class FlowActionPanelComponent {
    readonly undoRedoPerformed = output<void>();

    readonly actionIcons = [
        { icon: 'arrow-back-up', tooltip: 'Undo', action: 'undo' },
        { icon: 'arrow-forward-up', tooltip: 'Redo', action: 'redo' },
    ];

    private readonly undoRedoService = inject(UndoRedoService);
    private readonly tourActions = inject(CreateFlowTourActions);

    readonly canUndo = this.undoRedoService.canUndo;
    readonly canRedo = this.undoRedoService.canRedo;

    isActionDisabled(action: string): boolean {
        // `isActive` (not `nodeDeletionLocked`) so undo/redo stays dead for the whole Create Flow tour: on steps with
        // no deletion lock (editor-welcome, domain, flow-settings, open-node-palette…) clicking Undo could restore a
        // node a Back-handler just removed, dropping the user into a canvas state the step does not account for.
        if (action === 'undo') return !this.canUndo() || this.tourActions.isActive();
        if (action === 'redo') return !this.canRedo() || this.tourActions.isActive();
        return false;
    }

    handleAction(actionType: string): void {
        if (this.isActionDisabled(actionType)) return;
        switch (actionType) {
            case 'undo':
                this.undoRedoService.onUndo();
                this.undoRedoPerformed.emit();
                break;
            case 'redo':
                this.undoRedoService.onRedo();
                this.undoRedoPerformed.emit();
                break;
            default:
                console.warn('Action not implemented:', actionType);
                break;
        }
    }
}
