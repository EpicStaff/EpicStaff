import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { provideHttpClient } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { CUSTOM_ELEMENTS_SCHEMA } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { JsonEditorComponent } from '@shared/components';
import { Subject } from 'rxjs';

import { ToastService } from '../../../services/notifications';
import { DisplayedTelegramField } from '../../core/models/telegram-trigger.model';
import { TelegramTriggerEditingDialogComponent } from './telegram-trigger-editing-dialog.component';

// jsdom has no ResizeObserver; the overflow tooltips of the shell and its buttons only need it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

interface DialogRefFake {
    close: ReturnType<typeof vi.fn>;
    disableClose: boolean;
    keydownEvents: Subject<KeyboardEvent>;
    backdropClick: Subject<MouseEvent>;
}

function picked(parent: string, fieldName: string, variablePath: string): DisplayedTelegramField {
    return { parent, field_name: fieldName, variable_path: variablePath } as DisplayedTelegramField;
}

describe('TelegramTriggerEditingDialogComponent', () => {
    let fixture: ComponentFixture<TelegramTriggerEditingDialogComponent>;
    let dialogRef: DialogRefFake;
    let toastError: ReturnType<typeof vi.fn>;

    function open(selectedFields: DisplayedTelegramField[]): void {
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        dialogRef = {
            close: vi.fn(),
            disableClose: false,
            keydownEvents: new Subject(),
            backdropClick: new Subject(),
        };
        toastError = vi.fn();
        TestBed.configureTestingModule({
            imports: [TelegramTriggerEditingDialogComponent],
            providers: [
                // Icons load their SVG over HTTP.
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: DialogRef, useValue: dialogRef },
                { provide: DIALOG_DATA, useValue: selectedFields },
                { provide: ToastService, useValue: { error: toastError } },
            ],
        });
        // The JSON preview runs Monaco, which does not run in jsdom; it plays no part here.
        TestBed.overrideComponent(TelegramTriggerEditingDialogComponent, {
            remove: { imports: [JsonEditorComponent] },
            add: { schemas: [CUSTOM_ELEMENTS_SCHEMA] },
        });
        fixture = TestBed.createComponent(TelegramTriggerEditingDialogComponent);
        fixture.detectChanges();
    }

    afterEach(() => vi.unstubAllGlobals());

    function clickHeaderButton(label: string): void {
        Array.from((fixture.nativeElement as HTMLElement).querySelectorAll<HTMLButtonElement>('header button'))
            .find((button) => button.textContent?.trim() === label)!
            .click();
        fixture.detectChanges();
    }

    // The node saves exactly these three keys per field.
    it('closes on Confirm with each picked field as parent, name and variable path', () => {
        open([picked('message', 'text', 'variables.user_text'), picked('callback_query', 'data', 'variables.choice')]);

        clickHeaderButton('Confirm');

        expect(dialogRef.close.mock.calls).toEqual([
            [
                [
                    { parent: 'message', field_name: 'text', variable_path: 'variables.user_text' },
                    { parent: 'callback_query', field_name: 'data', variable_path: 'variables.choice' },
                ],
            ],
        ]);
    });

    it('stays open with an error on Confirm while a picked field has no variable path', () => {
        open([picked('message', 'text', '')]);

        clickHeaderButton('Confirm');

        expect(toastError).toHaveBeenCalledOnce();
        expect(dialogRef.close).not.toHaveBeenCalled();
    });

    it('closes with nothing to save on Escape', () => {
        open([picked('message', 'text', 'variables.user_text')]);

        dialogRef.keydownEvents.next(new KeyboardEvent('keydown', { key: 'Escape', cancelable: true }));

        expect(dialogRef.close.mock.calls).toEqual([[undefined]]);
    });

    it('stays open on a backdrop click, so a stray click keeps the picked fields', () => {
        open([picked('message', 'text', 'variables.user_text')]);

        dialogRef.backdropClick.next(new MouseEvent('click'));

        expect(dialogRef.disableClose).toBe(true);
        expect(dialogRef.close).not.toHaveBeenCalled();
    });
});
