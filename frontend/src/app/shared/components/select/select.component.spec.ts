import { ComponentFixture, TestBed } from '@angular/core/testing';

import { SelectComponent, SelectItem } from './select.component';

class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

describe('SelectComponent', () => {
    beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
    afterEach(() => vi.unstubAllGlobals());

    function render(items: SelectItem[]): ComponentFixture<SelectComponent> {
        const fixture = TestBed.createComponent(SelectComponent);
        fixture.componentRef.setInput('items', items);
        fixture.detectChanges();
        return fixture;
    }

    function trigger(fixture: ComponentFixture<SelectComponent>): HTMLButtonElement {
        return (fixture.nativeElement as HTMLElement).querySelector('.selector__btn') as HTMLButtonElement;
    }

    function clickOption(fixture: ComponentFixture<SelectComponent>, name: string): void {
        Array.from(document.querySelectorAll<HTMLElement>('.selector__option'))
            .find((option) => option.textContent!.includes(name))!
            .click();
        fixture.detectChanges();
    }

    // A button without a type submits its form: opening the dropdown would save the enclosing form.
    it('renders a trigger that does not submit an enclosing form', () => {
        expect(trigger(render([{ name: 'One', value: 1 }])).type).toBe('button');
    });

    it('points the trigger at the dropdown it controls only while the dropdown is open', () => {
        const fixture = render([{ name: 'One', value: 1 }]);
        expect(trigger(fixture).hasAttribute('aria-controls')).toBe(false);

        trigger(fixture).click();
        fixture.detectChanges();
        const dropdown = document.querySelector('.selector__dropdown')!;
        expect(dropdown.id).not.toBe('');
        expect(trigger(fixture).getAttribute('aria-controls')).toBe(dropdown.id);

        trigger(fixture).click();
        fixture.detectChanges();
        expect(trigger(fixture).hasAttribute('aria-controls')).toBe(false);
    });

    it('emits the value of a clicked option, and nothing for one that cannot be picked', () => {
        const fixture = render([
            { name: 'One', value: 1 },
            { name: 'Broken', value: 2, disabled: true },
            { name: 'Three', value: 3 },
        ]);
        const changed: unknown[] = [];
        fixture.componentInstance.changed.subscribe((value) => changed.push(value));

        trigger(fixture).click();
        fixture.detectChanges();
        clickOption(fixture, 'Broken');
        clickOption(fixture, 'Three');

        expect(changed).toEqual([3]);
        expect(trigger(fixture).textContent).toContain('Three');
    });

    it('emits the value of a trailing action without changing the selection', () => {
        const fixture = render([
            {
                name: 'gpt-large',
                value: 'gpt-large',
                trailingActionIcon: 'star-filled',
                trailingActionLabel: 'Favorite gpt-large',
            },
            { name: 'gpt-small', value: 'gpt-small' },
        ]);
        fixture.componentRef.setInput('selectedValue', 'gpt-small');
        fixture.detectChanges();
        const emitted: unknown[] = [];
        const changed: unknown[] = [];
        fixture.componentInstance.itemAction.subscribe((value) => emitted.push(value));
        fixture.componentInstance.changed.subscribe((value) => changed.push(value));

        trigger(fixture).click();
        fixture.detectChanges();
        document.querySelector<HTMLButtonElement>('[aria-label="Favorite gpt-large"]')!.click();
        fixture.detectChanges();

        expect(emitted).toEqual(['gpt-large']);
        expect(changed).toEqual([]);
        expect(trigger(fixture).textContent).toContain('gpt-small');
    });
});
