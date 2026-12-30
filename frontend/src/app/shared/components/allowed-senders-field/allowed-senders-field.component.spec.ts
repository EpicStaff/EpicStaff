import { Component, signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { FormControl } from '@angular/forms';
import { AllowedSenderEntryRules } from '@shared/utils';

import {
    AllowedSendersFieldComponent,
    AllowedSendersHints,
    AllowedSendersMode,
} from './allowed-senders-field.component';

const HINTS: AllowedSendersHints = {
    any: 'Every address may call.',
    list: 'Only the listed addresses may call.',
};

@Component({
    template: `<app-allowed-senders-field
        tooltipText="Who may call."
        maxEntriesText="Up to 50 entries"
        [modeControl]="modeControl"
        [listControl]="listControl"
        [mode]="modeControl.value ?? 'any'"
        [entries]="listControl.value ?? []"
        [rules]="rules"
        [hints]="hints"
        [error]="error()"
        [readonly]="readonly"
        [readonlyExtraEntries]="readonlyExtraEntries"
    >
        <div
            stringListExtraRows
            class="host-extra-row"
        >
            Telegram (published ranges)
        </div>
        <button
            stringListExtraActions
            type="button"
            class="host-extra-action"
        >
            + Add Telegram
        </button>
    </app-allowed-senders-field>`,
    imports: [AllowedSendersFieldComponent],
})
class HostComponent {
    readonly modeControl = new FormControl<AllowedSendersMode | null>('any');
    readonly listControl = new FormControl<string[] | null>([]);
    readonly hints = HINTS;
    rules: AllowedSenderEntryRules = { anyOptionLabel: 'Any address', allowsPresets: false };
    readonly error = signal<string | null>(null);
    readonly = false;
    readonlyExtraEntries: string[] = [];
}

/** jsdom has no ResizeObserver, which the overflow tooltips rendered here need. */
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

function render(setUp: (host: HostComponent) => void = () => undefined): ComponentFixture<HostComponent> {
    const fixture = TestBed.createComponent(HostComponent);
    setUp(fixture.componentInstance);
    fixture.detectChanges();
    return fixture;
}

function element(fixture: ComponentFixture<HostComponent>): HTMLElement {
    fixture.detectChanges();
    return fixture.nativeElement as HTMLElement;
}

function clickChoice(fixture: ComponentFixture<HostComponent>, label: string): void {
    Array.from(element(fixture).querySelectorAll<HTMLButtonElement>('.segmented__option'))
        .find((option) => option.textContent?.trim() === label)!
        .click();
    fixture.detectChanges();
}

function typeEntry(fixture: ComponentFixture<HostComponent>, value: string): void {
    const input = element(fixture).querySelector<HTMLInputElement>('app-string-list input')!;
    input.value = value;
    input.dispatchEvent(new Event('input'));
    fixture.detectChanges();
}

const squashed = (node: Element | null): string => node?.textContent?.replace(/\s+/g, ' ').trim() ?? '';

describe('AllowedSendersFieldComponent', () => {
    beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
    afterEach(() => vi.unstubAllGlobals());

    it('says what the picked choice means', () => {
        const fixture = render();
        expect(squashed(element(fixture))).toContain(HINTS.any);
        expect(squashed(element(fixture))).not.toContain(HINTS.list);

        clickChoice(fixture, 'Only these addresses');

        expect(squashed(element(fixture))).toContain(HINTS.list);
        expect(squashed(element(fixture))).not.toContain(HINTS.any);
    });

    it('is described by its hint, and by its error only while there is one', () => {
        const describedBy = (fixture: ComponentFixture<HostComponent>): string[] =>
            (element(fixture).querySelector('[role="group"]')?.getAttribute('aria-describedby') ?? '')
                .split(' ')
                .map((id) => squashed(document.getElementById(id)));

        const fixture = render();
        expect(describedBy(fixture)).toEqual([HINTS.any]);

        fixture.componentInstance.error.set('Add at least one address or range.');
        expect(describedBy(fixture)).toEqual([HINTS.any, 'Add at least one address or range.']);

        fixture.componentInstance.error.set(null);
        expect(describedBy(fixture)).toEqual([HINTS.any]);
    });

    it.each<[string, AllowedSendersMode, string[]]>([
        ['the entries, then the extra ones', 'list', ['10.0.0.1/32', '203.0.113.0/24', 'Telegram (published ranges)']],
        ['the Any choice', 'any', ['Any address']],
    ])('lists %s as text when read-only, with nothing to edit', (_case, mode, shown) => {
        const fixture = render((host) => {
            host.modeControl.setValue(mode);
            host.listControl.setValue(mode === 'list' ? ['10.0.0.1/32', '203.0.113.0/24'] : []);
            host.readonly = true;
            host.readonlyExtraEntries = ['Telegram (published ranges)'];
        });

        const entries = Array.from(element(fixture).querySelectorAll('[aria-label="Allowed senders"] li')).map(
            squashed
        );
        expect(entries).toEqual(shown);
        expect(element(fixture).querySelectorAll('input, .segmented__option, app-string-list')).toHaveLength(0);
    });

    it.each([
        { allowsPresets: false, valid: false },
        { allowsPresets: true, valid: true },
    ])(
        'takes a typed preset: entry as valid only where presets are allowed ($allowsPresets)',
        ({ allowsPresets, valid }) => {
            const fixture = render((host) => {
                host.rules = { anyOptionLabel: 'Any address', allowsPresets };
                host.modeControl.setValue('list');
            });

            typeEntry(fixture, 'preset:telegram');

            expect(fixture.componentInstance.listControl.value).toEqual(['preset:telegram']);
            expect(fixture.componentInstance.listControl.valid).toBe(valid);
        }
    );

    it("draws the parent's own rows and buttons inside the address list", () => {
        const fixture = render((host) => host.modeControl.setValue('list'));

        const list = element(fixture).querySelector('app-string-list');
        expect(list?.querySelector('.host-extra-row')).not.toBeNull();
        expect(list?.querySelector('.host-extra-action')).not.toBeNull();
    });
});
