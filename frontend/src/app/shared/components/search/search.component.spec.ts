// Pins what the search field shows and what term it reports: the field keeps exactly what the user typed, the term
// is the trimmed text (so spaces alone never start a new search), and a term set from outside replaces the field.
// Component layer: rendered in a host bound the way the pages bind it, driven through the input's DOM events.
import { Component, signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';

import { SearchComponent } from './search.component';

@Component({
    template: `<app-search
        [searchTerm]="term()"
        (searchTermChange)="onSearch($event)"
    />`,
    imports: [SearchComponent],
})
class TestHostComponent {
    readonly term = signal('');
    readonly reported: string[] = [];

    onSearch(term: string): void {
        this.reported.push(term);
        this.term.set(term);
    }
}

describe('SearchComponent', () => {
    let fixture: ComponentFixture<TestHostComponent>;

    function host(): TestHostComponent {
        return fixture.componentInstance;
    }

    function input(): HTMLInputElement {
        return (fixture.nativeElement as HTMLElement).querySelector('input') as HTMLInputElement;
    }

    function dispatchInput(value: string): void {
        input().value = value;
        input().dispatchEvent(new Event('input'));
    }

    async function settle(): Promise<void> {
        fixture.detectChanges();
        await fixture.whenStable();
    }

    async function type(value: string): Promise<void> {
        dispatchInput(value);
        await settle();
    }

    beforeEach(async () => {
        fixture = TestBed.createComponent(TestHostComponent);
        await settle();
    });

    it('keeps a typed trailing space in the field when two keystrokes land before change detection runs', async () => {
        dispatchInput('small');
        dispatchInput('small ');
        await settle();

        expect(input().value).toBe('small ');
        expect(host().term()).toBe('small');
    });

    it.each([
        ['report ', 'report'],
        ['  report', 'report'],
        ['  two words  ', 'two words'],
        ['   ', ''],
    ])('shows "%s" as typed and reports the term "%s"', async (typed, term) => {
        await type(typed);

        expect(input().value).toBe(typed);
        expect(host().term()).toBe(term);
    });

    it('reports nothing when only spaces around the term change, and reports a real change', async () => {
        await type('report');
        await type('report ');
        await type(' report ');
        await type('reports ');

        expect(host().reported).toEqual(['report', 'reports']);
    });

    it('replaces the typed text with a term set from outside', async () => {
        await type('small ');

        host().term.set('other');
        await settle();
        expect(input().value).toBe('other');

        host().term.set('');
        await settle();
        expect(input().value).toBe('');
    });

    it('empties the field and reports an empty term when the clear button is clicked', async () => {
        await type('report ');

        (fixture.nativeElement as HTMLElement).querySelector<HTMLButtonElement>('button')!.click();
        await settle();

        expect(input().value).toBe('');
        expect(host().term()).toBe('');
    });
});
