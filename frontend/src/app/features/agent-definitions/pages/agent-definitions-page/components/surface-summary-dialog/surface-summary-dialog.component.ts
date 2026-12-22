import { DIALOG_DATA } from '@angular/cdk/dialog';
import { ChangeDetectionStrategy, Component, computed, inject } from '@angular/core';
import { DialogShellComponent } from '@shared/components';

import { CombinedSurface, Surface } from '../../../../models/surface.model';
import { SurfaceCatalogsStore } from '../../../../services/surface-catalogs-store.service';
import { SurfaceCardComponent } from '../agent-detail/agent-surfaces-panel/surface-card/surface-card.component';

export interface SurfaceSummaryDialogData {
    combined: CombinedSurface;
    placeLabel: string;
    hideInstructions?: boolean;
    hideDescriptions?: boolean;
}

@Component({
    selector: 'app-surface-summary-dialog',
    imports: [DialogShellComponent, SurfaceCardComponent],
    templateUrl: './surface-summary-dialog.component.html',
    changeDetection: ChangeDetectionStrategy.OnPush,
    providers: [SurfaceCatalogsStore],
})
export class SurfaceSummaryDialogComponent {
    private readonly data = inject<SurfaceSummaryDialogData>(DIALOG_DATA);

    readonly dialogTitle = `${this.data.placeLabel} — Permission Summary`;
    readonly hideInstructions = this.data.hideInstructions ?? false;
    readonly hideDescriptions = this.data.hideDescriptions ?? false;

    readonly summarySurface = computed<Surface>(() => {
        const c = this.data.combined;
        return {
            id: -1,
            org: 0,
            created_by: null,
            last_edited_by: null,
            last_edited_at: null,
            name: `${this.data.placeLabel} summary`,
            instructions: c.instructions,
            owner_agent: null,
            group: null,
            python_tools: c.python_tools,
            mcp_tools: c.mcp_tools,
            storage_items: c.storage_items,
            knowledge: c.knowledge,
            created_at: '',
            updated_at: '',
        };
    });
}
