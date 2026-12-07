import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { Subject } from 'rxjs';

import { SaveVersionDialogComponent } from './save-version-dialog.component';

// jsdom has no ResizeObserver; app-button's collapse directive only needs it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

describe('SaveVersionDialogComponent', () => {
    let fixture: ComponentFixture<SaveVersionDialogComponent>;
    let close: ReturnType<typeof vi.fn>;
    let keydownEvents: Subject<KeyboardEvent>;

    beforeEach(() => {
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        close = vi.fn();
        keydownEvents = new Subject<KeyboardEvent>();
        TestBed.configureTestingModule({
            imports: [SaveVersionDialogComponent],
            providers: [
                { provide: DialogRef, useValue: { close, keydownEvents } },
                { provide: DIALOG_DATA, useValue: null },
            ],
        });
        fixture = TestBed.createComponent(SaveVersionDialogComponent);
        fixture.detectChanges();
    });

    afterEach(() => vi.unstubAllGlobals());

    const root = (): HTMLElement => fixture.nativeElement as HTMLElement;
    const createButton = (): HTMLButtonElement =>
        Array.from(root().querySelectorAll<HTMLButtonElement>('app-button button')).find(
            (button) => button.textContent?.trim() === 'Create'
        )!;

    function type(selector: string, value: string): void {
        const field = root().querySelector<HTMLInputElement | HTMLTextAreaElement>(selector)!;
        field.value = value;
        field.dispatchEvent(new Event('input'));
        field.dispatchEvent(new Event('blur'));
        fixture.detectChanges();
    }

    it('blocks a version whose name is only spaces and creates one with the trimmed name and description', () => {
        type('#versionName', '   ');

        expect(createButton().disabled).toBe(true);
        keydownEvents.next(new KeyboardEvent('keydown', { code: 'KeyS', ctrlKey: true }));
        expect(close).not.toHaveBeenCalled();

        type('#versionName', '  Release 1  ');
        type('#versionDescription', '  First cut  ');
        createButton().click();

        expect(close).toHaveBeenCalledExactlyOnceWith({ name: 'Release 1', description: 'First cut' });
    });
});
