import { Component } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { FormControl, ReactiveFormsModule } from '@angular/forms';

import { CustomInputComponent } from './form-input.component';

@Component({
    imports: [ReactiveFormsModule, CustomInputComponent],
    template: `<app-custom-input [formControl]="control" />`,
})
class HostComponent {
    readonly control = new FormControl('');
}

@Component({
    selector: 'app-initially-disabled-control-host',
    imports: [ReactiveFormsModule, CustomInputComponent],
    template: `<app-custom-input [formControl]="control" />`,
})
class InitiallyDisabledControlHostComponent {
    readonly control = new FormControl({ value: 'user@example.com', disabled: true });
}

@Component({
    selector: 'app-disabled-input-host',
    imports: [CustomInputComponent],
    template: `<app-custom-input [disabled]="true" />`,
})
class DisabledInputHostComponent {}

describe('CustomInputComponent', () => {
    it('passes typed text to its control, composed text only once composition ends, and shows control values', () => {
        const fixture = TestBed.createComponent(HostComponent);
        fixture.detectChanges();
        const control = fixture.componentInstance.control;
        const input: HTMLInputElement = fixture.nativeElement.querySelector('input');

        input.value = 'typed';
        input.dispatchEvent(new Event('input'));
        expect(control.value).toBe('typed');

        input.dispatchEvent(new CompositionEvent('compositionstart'));
        input.value = 'ni';
        input.dispatchEvent(new Event('input'));
        expect(control.value).toBe('typed');
        input.value = '你';
        input.dispatchEvent(new CompositionEvent('compositionend'));
        expect(control.value).toBe('你');

        control.setValue('from control');
        fixture.detectChanges();
        expect(input.value).toBe('from control');
    });

    it('disables and re-enables the input in the same change detection as its control', () => {
        const fixture = TestBed.createComponent(HostComponent);
        fixture.detectChanges();
        const input: HTMLInputElement = fixture.nativeElement.querySelector('input');

        fixture.componentInstance.control.disable();
        fixture.detectChanges();
        expect(input.disabled).toBe(true);

        fixture.componentInstance.control.enable();
        fixture.detectChanges();
        expect(input.disabled).toBe(false);
    });

    it.each([
        ['its control is created disabled', InitiallyDisabledControlHostComponent],
        ['its disabled input is set', DisabledInputHostComponent],
    ])('renders the input disabled from the start when %s', (_case, host) => {
        const disabledFixture = TestBed.createComponent<object>(host);
        disabledFixture.detectChanges();

        const disabledInput: HTMLInputElement = disabledFixture.nativeElement.querySelector('input');
        expect(disabledInput.disabled).toBe(true);
    });
});
