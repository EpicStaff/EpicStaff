import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { Component, inject } from '@angular/core';
import { MatTooltipModule } from '@angular/material/tooltip';
import { EntityKind } from '@shared/models';

import { AppSvgIconComponent } from '../app-svg-icon/app-svg-icon.component';
import { EntityAccessPanelComponent } from './entity-access-panel.component';

/** The item whose access is shown: an id, or a path for a file or folder. */
export type EntityAccessDialogData = { itemName: string; titleId?: string } & (
    | { entityKind: Exclude<EntityKind, 'file'>; entityId: number }
    | { entityKind: 'file'; path: string }
);

/** "Who has access" to one item in a dialog, for hosts with no room for the panel. Open it through the service. */
@Component({
    selector: 'app-entity-access-dialog',
    imports: [AppSvgIconComponent, MatTooltipModule, EntityAccessPanelComponent],
    template: `
        <div class="entity-access-dialog">
            <div class="entity-access-dialog__header">
                <div class="entity-access-dialog__heading">
                    <h2
                        class="entity-access-dialog__title"
                        [id]="data.titleId"
                    >
                        Who has access
                    </h2>
                    <p class="entity-access-dialog__item text-body">{{ data.itemName }}</p>
                </div>
                <button
                    class="entity-access-dialog__close"
                    type="button"
                    aria-label="Close dialog"
                    matTooltip="Close"
                    matTooltipPosition="above"
                    (click)="dialogRef.close()"
                >
                    <app-svg-icon
                        icon="x"
                        size="1.25rem"
                    />
                </button>
            </div>
            <div class="entity-access-dialog__content">
                <app-entity-access-panel
                    [entityKind]="data.entityKind"
                    [entityId]="data.entityKind === 'file' ? null : data.entityId"
                    [path]="data.entityKind === 'file' ? data.path : null"
                />
            </div>
        </div>
    `,
    styleUrls: ['./entity-access-dialog.component.scss'],
})
export class EntityAccessDialogComponent {
    protected readonly data = inject<EntityAccessDialogData>(DIALOG_DATA);
    protected readonly dialogRef = inject(DialogRef<void>);
}
