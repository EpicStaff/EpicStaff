import { Component } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { FormControl, ReactiveFormsModule } from '@angular/forms';
import { SecretsStorageService } from '@shared/services';
import { of } from 'rxjs';

import { KeyValueListComponent } from './key-value-list.component';

// jsdom has no ResizeObserver; the overflow tooltips only need it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));

function inputs(fixture: ComponentFixture<unknown>): HTMLInputElement[] {
    return Array.from((fixture.nativeElement as HTMLElement).querySelectorAll('input'));
}

function type(fixture: ComponentFixture<unknown>, input: HTMLInputElement, text: string): void {
    input.value = text;
    input.dispatchEvent(new Event('input'));
    fixture.detectChanges();
}

function provideSecrets(secretNames: string[]): void {
    const secrets = secretNames.map((name) => ({ name }));
    TestBed.configureTestingModule({
        providers: [
            {
                provide: SecretsStorageService,
                useValue: {
                    secrets: () => secrets,
                    usableSecrets: () => secrets,
                    getSecrets: () => of(secrets),
                } satisfies Partial<Record<keyof SecretsStorageService, unknown>>,
            },
        ],
    });
}

@Component({
    imports: [KeyValueListComponent, ReactiveFormsModule],
    template: `<app-key-value-list [formControl]="control" />`,
})
class HostComponent {
    readonly control = new FormControl<Record<string, string>>({});
}

describe('KeyValueListComponent', () => {
    function setup(secretNames: string[] = []) {
        provideSecrets(secretNames);
        const fixture = TestBed.createComponent(HostComponent);
        fixture.detectChanges();
        return { fixture, control: fixture.componentInstance.control };
    }

    it('keeps a half-filled row out of the value and invalid, then emits it with a trimmed name', () => {
        const { fixture, control } = setup();

        type(fixture, inputs(fixture)[0], '  X-Name  ');
        expect(control.invalid).toBe(true);
        expect(control.value).toEqual({});

        type(fixture, inputs(fixture)[1], 'abc');
        expect(control.valid).toBe(true);
        expect(control.value).toEqual({ 'X-Name': 'abc' });
    });

    it('is invalid when a saved row has a bad header name and valid once the user fixes it', () => {
        const { fixture, control } = setup();
        control.setValue({ 'bad name': 'x' });
        fixture.detectChanges();
        expect(control.invalid).toBe(true);

        type(fixture, inputs(fixture)[0], 'good-name');
        expect(control.valid).toBe(true);
        expect(control.value).toEqual({ 'good-name': 'x' });
    });

    it('recomputes validity after reset or patchValue without events', () => {
        const { fixture, control } = setup();
        control.setValue({ 'bad name': 'x' }, { emitEvent: false });
        fixture.detectChanges();
        expect(control.invalid).toBe(true);

        control.reset({}, { emitEvent: false });
        fixture.detectChanges();
        expect(control.valid).toBe(true);
    });

    it('does not emit or mark the control dirty when the value is written programmatically', async () => {
        const { fixture, control } = setup();
        const emitted: unknown[] = [];
        control.valueChanges.subscribe((value) => emitted.push(value));
        control.setValue({ 'X-Name': 'a' }, { emitEvent: false });
        fixture.detectChanges();
        await fixture.whenStable();

        expect(emitted).toEqual([]);
        expect(control.dirty).toBe(false);
        expect(control.touched).toBe(false);
        expect(inputs(fixture)[0].value).toBe('X-Name');
    });

    it('emits an empty, valid value once the last real row is cleared', () => {
        const { fixture, control } = setup();
        type(fixture, inputs(fixture)[0], 'X-Name');
        type(fixture, inputs(fixture)[1], 'abc');
        type(fixture, inputs(fixture)[0], '');
        type(fixture, inputs(fixture)[1], '');

        expect(control.value).toEqual({});
        expect(control.valid).toBe(true);
    });

    it('rejects a duplicate name case-insensitively', () => {
        const { fixture, control } = setup();
        control.setValue({ 'X-Name': 'a' });
        fixture.detectChanges();
        type(fixture, inputs(fixture)[2], 'x-name');
        type(fixture, inputs(fixture)[3], 'b');

        expect(control.invalid).toBe(true);
    });

    it('stops blocking once a half-filled row is removed', () => {
        const { fixture, control } = setup();
        type(fixture, inputs(fixture)[0], 'X-Name');
        expect(control.invalid).toBe(true);

        (fixture.nativeElement as HTMLElement).querySelector<HTMLButtonElement>('.kv-list__remove-btn')!.click();
        fixture.detectChanges();

        expect(control.valid).toBe(true);
    });

    it('stores a picked secret as a secret reference', async () => {
        const { fixture, control } = setup(['openai-key', 'anthropic-key']);
        type(fixture, inputs(fixture)[0], 'X-Key');
        const valueInput = inputs(fixture)[1];

        valueInput.dispatchEvent(new FocusEvent('focus'));
        type(fixture, valueInput, 'open');
        const suggestions = Array.from(document.querySelectorAll<HTMLButtonElement>('.kv-list__suggestion-item'));
        expect(suggestions.map((button) => button.textContent!.trim())).toEqual(['openai-key']);

        suggestions[0].click();
        fixture.detectChanges();
        await fixture.whenStable();

        expect(control.value).toEqual({ 'X-Key': 'epicstaff_secret(openai-key)' });
    });
});

@Component({
    imports: [KeyValueListComponent, ReactiveFormsModule],
    template: `<app-key-value-list
        [formControl]="control"
        rowLabel="Option"
        [secretSuggestions]="false"
        [headerRules]="false"
    />`,
})
class PlainHostComponent {
    readonly control = new FormControl<Record<string, string>>({});
}

describe('KeyValueListComponent as a plain name-to-text list', () => {
    it('accepts a name with spaces and keeps a secret-looking value as plain text', async () => {
        provideSecrets([]);
        const fixture = TestBed.createComponent(PlainHostComponent);
        fixture.detectChanges();
        const control = fixture.componentInstance.control;

        control.setValue({ eng: 'epicstaff_secret(key)' });
        fixture.detectChanges();
        await fixture.whenStable();
        expect(inputs(fixture)[1].value).toBe('epicstaff_secret(key)');

        type(fixture, inputs(fixture)[2], 'Very senior');
        type(fixture, inputs(fixture)[3], 'Ten years or more');

        expect(control.valid).toBe(true);
        expect(control.value).toEqual({ eng: 'epicstaff_secret(key)', 'Very senior': 'Ten years or more' });
    });
});
