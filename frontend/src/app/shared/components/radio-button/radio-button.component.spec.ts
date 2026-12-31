import { ComponentFixture, TestBed } from '@angular/core/testing';

import { RadioButtonComponent } from './radio-button.component';

describe('RadioButtonComponent', () => {
    let fixture: ComponentFixture<RadioButtonComponent>;

    function optionButton(label: string): HTMLButtonElement {
        const button = Array.from((fixture.nativeElement as HTMLElement).querySelectorAll('button')).find(
            (candidate) => candidate.textContent?.trim() === label
        );
        if (!button) throw new Error(`No ${label} option`);
        return button;
    }

    beforeEach(() => {
        TestBed.configureTestingModule({ imports: [RadioButtonComponent] });
        fixture = TestBed.createComponent(RadioButtonComponent);
        fixture.componentRef.setInput('mod', 'segmented');
        fixture.componentRef.setInput('options', [
            { value: 'telegram', label: 'Telegram' },
            { value: 'bridge', label: 'Bridge' },
        ]);
        fixture.detectChanges();
    });

    it("puts the focus on the button of the option with the value, and leaves it alone for a value it doesn't offer", () => {
        fixture.componentInstance.focusOption('bridge');
        expect(document.activeElement).toBe(optionButton('Bridge'));

        fixture.componentInstance.focusOption('email');
        expect(document.activeElement).toBe(optionButton('Bridge'));
    });
});
