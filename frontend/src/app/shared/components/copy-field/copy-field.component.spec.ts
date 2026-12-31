import { Clipboard } from '@angular/cdk/clipboard';
import { ComponentFixture, TestBed } from '@angular/core/testing';

import { ToastService } from '../../../services/notifications';
import { CopyFieldComponent } from './copy-field.component';

class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

const toast = { info: vi.fn(), error: vi.fn() };
const clipboard = { copy: vi.fn() };

function render(hidden: boolean): ComponentFixture<CopyFieldComponent> {
    TestBed.configureTestingModule({
        providers: [
            { provide: ToastService, useValue: toast },
            { provide: Clipboard, useValue: clipboard },
        ],
    });
    const fixture = TestBed.createComponent(CopyFieldComponent);
    fixture.componentRef.setInput('value', 'secret-value');
    fixture.componentRef.setInput('hidden', hidden);
    fixture.detectChanges();
    return fixture;
}

const shownValue = (fixture: ComponentFixture<CopyFieldComponent>): string =>
    (fixture.nativeElement as HTMLElement).querySelector('.value')?.textContent?.trim() ?? '';

describe('CopyFieldComponent', () => {
    beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
    afterEach(() => {
        vi.unstubAllGlobals();
        vi.clearAllMocks();
    });

    const clickCopy = (fixture: ComponentFixture<CopyFieldComponent>): void => {
        ((fixture.nativeElement as HTMLElement).querySelector('app-button button') as HTMLButtonElement).click();
        fixture.detectChanges();
    };

    it('copies the full value, even while it is masked, and reports it copied', () => {
        clipboard.copy.mockReturnValue(true);
        const fixture = render(true);
        const copied = vi.fn();
        fixture.componentInstance.onCopied.subscribe(copied);

        clickCopy(fixture);

        expect(clipboard.copy).toHaveBeenCalledWith('secret-value');
        expect(copied).toHaveBeenCalledTimes(1);
        expect(toast.error).not.toHaveBeenCalled();
    });

    it('reports an error and does not report it copied when copying fails', () => {
        clipboard.copy.mockReturnValue(false);
        const fixture = render(false);
        const copied = vi.fn();
        fixture.componentInstance.onCopied.subscribe(copied);

        clickCopy(fixture);

        expect(copied).not.toHaveBeenCalled();
        expect(toast.error).toHaveBeenCalledTimes(1);
        expect(toast.info).not.toHaveBeenCalled();
    });

    it('puts the focus on Copy on request', () => {
        const fixture = render(true);

        fixture.componentInstance.focusCopyButton();

        expect(document.activeElement).toBe((fixture.nativeElement as HTMLElement).querySelector('app-button button'));
    });

    it('masks a hidden value until the visibility toggle is clicked', () => {
        const fixture = render(true);
        expect(shownValue(fixture)).toBe('••••••••••••');

        ((fixture.nativeElement as HTMLElement).querySelector('.icon-btn') as HTMLButtonElement).click();
        fixture.detectChanges();

        expect(shownValue(fixture)).toBe('secret-value');
    });
});
