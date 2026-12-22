import { Component, signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';

import { CheckboxComponent } from './checkbox.component';

@Component({
    imports: [CheckboxComponent],
    template: `
        <label>
            <app-checkbox [ariaDescribedBy]="describedBy()" />
            Remember me
        </label>
        <p id="remember-hint">Keeps you signed in on this device.</p>
    `,
})
class HostComponent {
    readonly describedBy = signal<string | null>(null);
}

describe('CheckboxComponent', () => {
    let fixture: ComponentFixture<HostComponent>;

    function box(): HTMLInputElement {
        return (fixture.nativeElement as HTMLElement).querySelector<HTMLInputElement>('input[type="checkbox"]')!;
    }

    beforeEach(() => {
        TestBed.configureTestingModule({ imports: [HostComponent] });
        fixture = TestBed.createComponent(HostComponent);
        fixture.detectChanges();
    });

    it('has no description unless given one', () => {
        expect(box().hasAttribute('aria-describedby')).toBe(false);
    });

    it('is described by the elements it is given, and by none once they are taken away', () => {
        fixture.componentInstance.describedBy.set('remember-hint');
        fixture.detectChanges();

        const describedBy = box().getAttribute('aria-describedby')!;
        expect((fixture.nativeElement as HTMLElement).querySelector(`#${describedBy}`)!.textContent).toBe(
            'Keeps you signed in on this device.'
        );

        fixture.componentInstance.describedBy.set(null);
        fixture.detectChanges();
        expect(box().hasAttribute('aria-describedby')).toBe(false);
    });
});
