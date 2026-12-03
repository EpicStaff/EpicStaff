import { TestBed } from '@angular/core/testing';

import { ToggleSwitchComponent } from './toggle-switch.component';

describe('ToggleSwitchComponent', () => {
    function mount(options: { disabled?: boolean } = {}) {
        const fixture = TestBed.createComponent(ToggleSwitchComponent);
        fixture.componentRef.setInput('disabled', options.disabled ?? false);
        fixture.detectChanges();
        const changes: boolean[] = [];
        fixture.componentInstance.checkedChange.subscribe((checked) => changes.push(checked));
        const checkbox: HTMLInputElement = fixture.nativeElement.querySelector('input');
        return { fixture, changes, checkbox };
    }

    function pressEnter(element: HTMLElement): KeyboardEvent {
        const event = new KeyboardEvent('keydown', { key: 'Enter', code: 'Enter', bubbles: true, cancelable: true });
        element.dispatchEvent(event);
        return event;
    }

    it('flips on Enter, as on a click', () => {
        const { fixture, changes, checkbox } = mount();

        const enter = pressEnter(checkbox);
        fixture.detectChanges();
        pressEnter(checkbox);

        expect(changes).toEqual([true, false]);
        expect(enter.defaultPrevented).toBe(true);
    });

    it('keeps the focus while aria-disabled, which it tells assistive technology', () => {
        const { fixture, checkbox } = mount();
        document.body.appendChild(fixture.nativeElement);
        checkbox.focus();

        fixture.componentRef.setInput('ariaDisabled', true);
        fixture.detectChanges();

        expect(document.activeElement).toBe(checkbox);
        expect(checkbox.getAttribute('aria-disabled')).toBe('true');
        (fixture.nativeElement as HTMLElement).remove();
    });

    /** The accessible description: the text of every element the switch names, as a screen reader joins them. */
    function description(checkbox: HTMLInputElement): string {
        return (checkbox.getAttribute('aria-describedby') ?? '')
            .split(' ')
            .filter((id) => id !== '')
            .map((id) => document.getElementById(id)?.textContent?.trim())
            .join(' ');
    }

    it("is described by a host's tooltip, but not by its name, which is already its label", async () => {
        const { fixture, checkbox } = mount();
        fixture.componentRef.setInput('ariaLabel', 'invoices online');
        fixture.detectChanges();
        document.body.appendChild(fixture.nativeElement);
        await fixture.whenStable();
        expect(description(checkbox)).toBe('');

        fixture.componentRef.setInput('tooltip', 'Online. Applies at once.');
        fixture.detectChanges();
        await fixture.whenStable();

        expect(checkbox.getAttribute('aria-label')).toBe('invoices online');
        expect(description(checkbox)).toBe('Online. Applies at once.');
        (fixture.nativeElement as HTMLElement).remove();
    });

    it('stays as it is on Enter while disabled', () => {
        const { changes, checkbox } = mount({ disabled: true });

        pressEnter(checkbox);

        expect(changes).toEqual([]);
    });
});
