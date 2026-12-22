import { Dialog } from '@angular/cdk/dialog';
import { TestBed } from '@angular/core/testing';
import { of } from 'rxjs';

import { ConfirmationDialogService, ConfirmationResult } from './confimation-dialog.service';
import { ConfirmationDialogData, DialogResult } from './confirmation-dialog.component';

describe('ConfirmationDialogService', () => {
    let open: ReturnType<typeof vi.fn>;
    let dialogResult: DialogResult | undefined;

    beforeEach(() => {
        dialogResult = { action: 'confirm' };
        open = vi.fn(() => ({ closed: of(dialogResult) }));
        TestBed.configureTestingModule({
            providers: [{ provide: Dialog, useValue: { open } }],
        });
    });

    function service(): ConfirmationDialogService {
        return TestBed.inject(ConfirmationDialogService);
    }

    it.each<[string, DialogResult | undefined, ConfirmationResult]>([
        ['confirmed', { action: 'confirm' }, true],
        ['cancelled', { action: 'cancel' }, false],
        ['dismissed with its ×, Esc or the backdrop', undefined, 'close'],
    ])('emits the answer of a dialog %s', (_case, result, expected) => {
        dialogResult = result;
        let answer: ConfirmationResult | undefined;

        service()
            .confirm({ title: 'Sure?', message: 'Sure?' })
            .subscribe((value) => (answer = value));

        expect(answer).toBe(expected);
    });

    it('opens every confirmation with the shared 560px size and no panel class of its own', () => {
        service().confirm({ title: 'Sure?', message: 'Sure?' }).subscribe();

        const config = open.mock.calls[0][1];
        expect(config.width).toBe('560px');
        expect(config.panelClass).toBeUndefined();
    });

    it('escapes the item name in the recycle-bin prompt, truncating it before escaping', () => {
        service().confirmMoveToRecycleBin('<b>x</b>', 7).subscribe();
        service()
            .confirmMoveToRecycleBin(`${'a'.repeat(49)}&${'b'.repeat(10)}`, 7, 50)
            .subscribe();

        const messages = open.mock.calls.map((call) => (call[1].data as ConfirmationDialogData).message);
        expect(messages[0]).toBe(
            'Are you sure you want to delete <strong>&lt;b&gt;x&lt;/b&gt;</strong>? ' +
                'It moves to the recycle bin, where you can restore it for 7 days.'
        );
        expect(messages[1]).toContain(`<strong>${'a'.repeat(49)}&amp;...</strong>`);
    });
});
