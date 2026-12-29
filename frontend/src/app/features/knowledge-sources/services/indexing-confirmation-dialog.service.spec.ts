import { Dialog, DialogConfig } from '@angular/cdk/dialog';
import { TestBed } from '@angular/core/testing';
import { firstValueFrom, Observable, of } from 'rxjs';

import { IndexingConfirmationDialogService } from './indexing-confirmation-dialog.service';

describe('IndexingConfirmationDialogService.confirm', () => {
    it('answers close, never a start, for a dialog dismissed with Escape or the close button', async () => {
        const open = vi.fn<(component: unknown, config: DialogConfig) => { closed: Observable<undefined> }>(() => ({
            closed: of(undefined),
        }));
        TestBed.configureTestingModule({ providers: [{ provide: Dialog, useValue: { open } }] });
        const service = TestBed.inject(IndexingConfirmationDialogService);

        const answer = await firstValueFrom(
            service.confirm({ documents: [], ragType: 'naive', embedderName: null, llmName: null })
        );

        expect(answer).toBe('close');
        // An opener's disableClose would leave Esc to the dialog, which has no Esc of its own.
        expect(open.mock.calls[0][1].disableClose).not.toBe(true);
    });
});
