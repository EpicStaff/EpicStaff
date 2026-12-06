import { Dialog, DialogRef } from '@angular/cdk/dialog';
import { inject, Injectable } from '@angular/core';

import { EntityAccessDialogComponent, EntityAccessDialogData } from './entity-access-dialog.component';

@Injectable({ providedIn: 'root' })
export class EntityAccessDialogService {
    private readonly dialog = inject(Dialog);
    private openedCount = 0;

    /** Pass `restoreFocusTo` when opened from a menu: the menu item that had the focus dies with the menu. */
    open(item: EntityAccessDialogData, restoreFocusTo?: HTMLElement): DialogRef<void, EntityAccessDialogComponent> {
        const titleId = `entity-access-dialog-title-${++this.openedCount}`;
        return this.dialog.open<void, EntityAccessDialogData, EntityAccessDialogComponent>(
            EntityAccessDialogComponent,
            { ariaLabelledBy: titleId, restoreFocus: restoreFocusTo ?? true, data: { ...item, titleId } }
        );
    }
}
