import { TestBed } from '@angular/core/testing';

import { TourContent } from '../../model/tour-content';
import { TourStepButtons } from '../tour-renderer';
import { TourPopoverComponent } from './tour-popover.component';

// jsdom has no ResizeObserver; app-button's overflow directive only needs it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

const ALL_BUTTONS: TourStepButtons = {
    next: 'Next',
    nextProxiesTarget: false,
    nextDisabled: false,
    back: 'Back',
    skip: 'Skip',
    skipTo: 'Jump to end',
    skipToPrimary: false,
    close: true,
};

function renderPopover(content: TourContent): HTMLElement {
    const fixture = TestBed.createComponent(TourPopoverComponent);
    fixture.componentRef.setInput('content', content);
    fixture.componentRef.setInput('buttons', ALL_BUTTONS);
    fixture.componentRef.setInput('progress', null);
    fixture.componentRef.setInput('pending', false);
    fixture.detectChanges();
    return fixture.nativeElement as HTMLElement;
}

describe('TourPopoverComponent', () => {
    beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
    afterEach(() => vi.unstubAllGlobals());

    it('renders text runs as text, emphasising strong runs, and never parses markup in the copy', () => {
        const element = renderPopover({
            title: 'Save <b>now</b>',
            body: [
                'Plain <img src=x onerror=alert(1)> text',
                [{ text: 'Click ' }, { text: 'Update default models', strong: true }, { text: '.' }],
            ],
        });

        const [plain, formatted] = Array.from(element.querySelectorAll('p'));
        expect(element.querySelector('h2')?.textContent?.trim()).toBe('Save <b>now</b>');
        expect(plain.textContent?.trim()).toBe('Plain <img src=x onerror=alert(1)> text');
        expect(element.querySelector('img, b')).toBeNull();
        expect(formatted.textContent).toBe('Click Update default models.');
        expect(formatted.querySelector('strong')?.textContent).toBe('Update default models');
    });
});
