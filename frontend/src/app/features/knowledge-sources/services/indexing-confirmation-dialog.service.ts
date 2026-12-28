import { Dialog } from '@angular/cdk/dialog';
import { inject, Injectable } from '@angular/core';
import { ConfirmationResult, dialogShellConfig } from '@shared/components';
import { map, Observable } from 'rxjs';

import {
    IndexingConfirmationDialogComponent,
    IndexingConfirmationDialogData,
} from '../components/indexing-confirmation-dialog/indexing-confirmation-dialog.component';

/** Opens the "Confirm Indexing" dialog; answers like `ConfirmationDialogService.confirm`. */
@Injectable({
    providedIn: 'root',
})
export class IndexingConfirmationDialogService {
    private readonly dialog = inject(Dialog);

    /** `true` to start indexing, `false` on Cancel, `'close'` on the close button or Esc (both close with no result). */
    confirm(data: IndexingConfirmationDialogData): Observable<ConfirmationResult> {
        return this.dialog
            .open<
                ConfirmationResult,
                IndexingConfirmationDialogData
            >(IndexingConfirmationDialogComponent, dialogShellConfig({ data }))
            .closed.pipe(map((result) => result ?? 'close'));
    }
}
