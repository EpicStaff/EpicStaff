import { Dialog } from '@angular/cdk/dialog';
import { TestBed } from '@angular/core/testing';
import { firstValueFrom, of } from 'rxjs';

import { IndexingConfirmationDialogService } from './indexing-confirmation-dialog.service';

describe('IndexingConfirmationDialogService.confirm', () => {
    it('answers close, never a start, for a dialog dismissed with Escape or a click outside', async () => {
        TestBed.configureTestingModule({
            providers: [{ provide: Dialog, useValue: { open: () => ({ closed: of(undefined) }) } }],
        });
        const service = TestBed.inject(IndexingConfirmationDialogService);

        const answer = await firstValueFrom(
            service.confirm({ documents: [], ragType: 'naive', embedderName: null, llmName: null })
        );

        expect(answer).toBe('close');
    });
});
