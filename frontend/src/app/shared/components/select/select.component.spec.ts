import { getDebugNode } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { MatTooltip } from '@angular/material/tooltip';

import { SelectComponent, SelectItem } from './select.component';

class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

describe('SelectComponent', () => {
    beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
    afterEach(() => vi.unstubAllGlobals());

    /** The panel renders in a CDK overlay, outside the component's own element. */
    function openPanel(items: SelectItem[], grouped: boolean): ComponentFixture<SelectComponent> {
        const fixture = TestBed.createComponent(SelectComponent);
        fixture.componentRef.setInput('items', items);
        fixture.componentRef.setInput('grouped', grouped);
        fixture.componentRef.setInput('showSearch', true);
        fixture.detectChanges();
        fixture.componentInstance.openDropdown();
        fixture.detectChanges();
        return fixture;
    }

    function rows(): string[] {
        return Array.from(document.querySelectorAll('.selector__option .selector__text')).map((node) =>
            node.textContent!.trim()
        );
    }

    function headings(): string[] {
        return Array.from(document.querySelectorAll('.selector__group-label')).map((node) => node.textContent!.trim());
    }

    function search(fixture: ComponentFixture<SelectComponent>, term: string): void {
        const field = document.querySelector('.selector__search') as HTMLInputElement;
        field.value = term;
        field.dispatchEvent(new Event('input'));
        fixture.detectChanges();
    }

    // A button without a type submits its form: opening the dropdown would save the enclosing form.
    it('renders a trigger that does not submit an enclosing form', () => {
        const fixture = TestBed.createComponent(SelectComponent);
        fixture.componentRef.setInput('items', [{ name: 'One', value: 1 }]);
        fixture.detectChanges();

        const trigger = (fixture.nativeElement as HTMLElement).querySelector('.selector__btn') as HTMLButtonElement;

        expect(trigger.type).toBe('button');
    });

    // The trigger already shows the selected value: a tooltip only adds something once the value is cut.
    it.each([
        ['fits', 100, true],
        ['is cut by the ellipsis', 300, false],
    ])('offers the selected value as a tooltip only when it %s', (_case, scrollWidth, disabled) => {
        // Frames wait until the text has its (hand-set) size: jsdom lays nothing out.
        const frames: FrameRequestCallback[] = [];
        vi.stubGlobal('requestAnimationFrame', (callback: FrameRequestCallback) => frames.push(callback));
        const fixture = TestBed.createComponent(SelectComponent);
        fixture.componentRef.setInput('items', [{ name: 'A rather long option name', value: 1 }]);
        fixture.componentInstance.writeValue(1);
        fixture.detectChanges();
        const text = (fixture.nativeElement as HTMLElement).querySelector('.selector__text') as HTMLElement;
        Object.defineProperty(text, 'scrollWidth', { configurable: true, value: scrollWidth });
        Object.defineProperty(text, 'clientWidth', { configurable: true, value: 100 });

        frames.splice(0).forEach((frame) => frame(0));

        const tooltip = getDebugNode(text)!.injector.get(MatTooltip);
        expect(tooltip.message).toBe('A rather long option name');
        expect(tooltip.disabled).toBe(disabled);
    });

    it('ignores a click on an option that cannot be picked', () => {
        const fixture = openPanel([{ name: 'broken', value: 1, disabled: true }], false);

        document.querySelector<HTMLElement>('.selector__option--disabled')!.click();
        fixture.detectChanges();

        expect(fixture.componentInstance.selectedValue()).toBeNull();
        // The panel stays open: nothing was chosen, so there is nothing to close it for.
        expect(fixture.componentInstance.open()).toBe(true);
    });

    it('shows what an option carries, and paints its status label', () => {
        openPanel(
            [{ name: 'api-service', value: 1, meta: 'fastapi, uvicorn +2', tip: 'Building', tipColor: 'var(--x)' }],
            false
        );

        expect(document.querySelector('.selector__meta')!.textContent!.trim()).toBe('fastapi, uvicorn +2');
        expect(document.querySelector('.selector__tip')!.getAttribute('style')).toContain('var(--x)');
    });

    it('leaves out both cells for an option that carries neither', () => {
        openPanel([{ name: 'plain', value: 1 }], false);

        expect(document.querySelector('.selector__meta')).toBeNull();
        expect(document.querySelector('.selector__tip')).toBeNull();
    });

    describe('grouping', () => {
        const ITEMS: SelectItem[] = [
            { name: 'None', value: null },
            { name: 'beta', value: 2, group: 'Favorites' },
            { name: 'alpha', value: 1, group: 'Favorites' },
            { name: 'gamma', value: 3, group: 'All' },
        ];

        it('leaves the items alone when grouping is off', () => {
            openPanel(ITEMS, false);

            expect(headings()).toEqual([]);
            expect(rows()).toEqual(['None', 'beta', 'alpha', 'gamma']);
        });

        it('puts the items without a group first and under no heading', () => {
            openPanel(ITEMS, true);

            expect(headings()).toEqual(['Favorites', 'All']);
            // 'beta' before 'alpha': the order inside a group is the caller's, not re-sorted.
            expect(rows()).toEqual(['None', 'beta', 'alpha', 'gamma']);
        });

        it('narrows within the groups when searching instead of collapsing them', () => {
            const fixture = openPanel(ITEMS, true);

            search(fixture, 'a');

            expect(headings()).toEqual(['Favorites', 'All']);
            // 'None' is outside the groups, so the search leaves it where it is.
            expect(rows()).toEqual(['None', 'beta', 'alpha', 'gamma']);
        });

        it('drops a heading whose items the search left out', () => {
            const fixture = openPanel(ITEMS, true);

            search(fixture, 'gam');

            expect(headings()).toEqual(['All']);
            expect(rows()).toEqual(['None', 'gamma']);
        });

        it('keeps the fixed row, and no empty notice, when the search matches nothing', () => {
            const fixture = openPanel(ITEMS, true);

            search(fixture, 'nothing matches this');

            expect(headings()).toEqual([]);
            expect(rows()).toEqual(['None']);
            expect(document.querySelector('.selector__option--empty')).toBeNull();
        });
    });

    describe('a trailing action', () => {
        const STARRED: SelectItem = {
            name: 'gpt-large',
            value: 'gpt-large',
            trailingActionIcon: 'star-filled',
            trailingActionLabel: 'Favorite gpt-large',
            trailingActionPressed: true,
            trailingActionTooltip: 'Remove from favorites',
        };
        const PLAIN: SelectItem = { name: 'gpt-small', value: 'gpt-small' };

        function actions(): HTMLButtonElement[] {
            return Array.from(document.querySelectorAll<HTMLButtonElement>('.selector__option-action'));
        }

        it('is offered only on the options that have one, beside the option and not inside it', () => {
            openPanel([STARRED, PLAIN], false);

            expect(actions().map((action) => action.getAttribute('aria-label'))).toEqual(['Favorite gpt-large']);
            expect(actions()[0].closest('.selector__option')).toBeNull();
            expect(rows()).toEqual(['gpt-large', 'gpt-small']);
        });

        it('emits the item value, and leaves the selection and the panel as they are', () => {
            const fixture = openPanel([STARRED, PLAIN], false);
            const emitted: unknown[] = [];
            fixture.componentInstance.itemAction.subscribe((value) => emitted.push(value));

            actions()[0].click();
            fixture.detectChanges();

            expect(emitted).toEqual(['gpt-large']);
            expect(fixture.componentInstance.selectedValue()).toBeNull();
            expect(fixture.componentInstance.open()).toBe(true);
        });

        it.each([
            ['on', true, 'true'],
            ['off', false, 'false'],
            ['not a toggle', undefined, null],
        ])('says a toggle that is %s through aria-pressed', (_case, pressed, ariaPressed) => {
            openPanel([{ ...STARRED, trailingActionPressed: pressed }], false);

            expect(actions()[0].getAttribute('aria-pressed')).toBe(ariaPressed);
            expect(actions()[0].classList.contains('selector__option-action--pressed')).toBe(pressed === true);
        });

        it('takes its tooltip from the tooltip given, else from its name', () => {
            openPanel(
                [STARRED, { ...STARRED, name: 'other', value: 'other', trailingActionTooltip: undefined }],
                false
            );

            const tooltips = actions().map((action) => getDebugNode(action)!.injector.get(MatTooltip).message);
            expect(tooltips).toEqual(['Remove from favorites', 'Favorite gpt-large']);
        });

        it('keeps its options under their group headings', () => {
            openPanel(
                [
                    { ...STARRED, group: 'Favorites' },
                    { ...STARRED, group: 'All models' },
                    { ...PLAIN, group: 'All models' },
                ],
                true
            );

            expect(headings()).toEqual(['Favorites', 'All models']);
            expect(rows()).toEqual(['gpt-large', 'gpt-large', 'gpt-small']);
            expect(actions()).toHaveLength(2);
        });
    });

    it.each([
        ['shows the selected tip in the trigger when opted in', true, 'Default'],
        ['keeps the trigger to the name by default', false, undefined],
    ])('%s', (_case, showTipInTrigger, expectedTip) => {
        const fixture = TestBed.createComponent(SelectComponent);
        fixture.componentRef.setInput('items', [{ name: 'One', tip: 'Default', value: 1 }]);
        fixture.componentRef.setInput('selectedValue', 1);
        fixture.componentRef.setInput('showTipInTrigger', showTipInTrigger);
        fixture.detectChanges();

        const tip = (fixture.nativeElement as HTMLElement).querySelector('.selector__btn .selector__tip');

        expect(tip?.textContent?.trim()).toBe(expectedTip);
    });

    // The trigger names itself after the external label, then its own text, so the selected value is read too.
    it('labels the trigger by the given label and its own text', () => {
        const fixture = TestBed.createComponent(SelectComponent);
        fixture.componentRef.setInput('items', [{ name: 'One', value: 1 }]);
        fixture.componentRef.setInput('ariaLabelledby', 'retention-label');
        fixture.detectChanges();

        const trigger = (fixture.nativeElement as HTMLElement).querySelector('.selector__btn') as HTMLButtonElement;

        expect(trigger.getAttribute('aria-labelledby')).toBe(`retention-label ${trigger.id}`);
        expect(trigger.id).not.toBe('');
    });

    it('leaves aria-labelledby off when no label is given', () => {
        const fixture = TestBed.createComponent(SelectComponent);
        fixture.componentRef.setInput('items', [{ name: 'One', value: 1 }]);
        fixture.detectChanges();

        const trigger = (fixture.nativeElement as HTMLElement).querySelector('.selector__btn') as HTMLButtonElement;

        expect(trigger.hasAttribute('aria-labelledby')).toBe(false);
    });

    describe('a clear button', () => {
        function openWithClear(clearLabel: string | null, value: number | null): ComponentFixture<SelectComponent> {
            const fixture = TestBed.createComponent(SelectComponent);
            fixture.componentRef.setInput('items', [
                { name: 'One', value: 1 },
                { name: 'Two', value: 2 },
            ]);
            fixture.componentRef.setInput('clearLabel', clearLabel);
            fixture.componentInstance.writeValue(value);
            fixture.detectChanges();
            fixture.componentInstance.openDropdown();
            fixture.detectChanges();
            return fixture;
        }

        function clearButton(): HTMLButtonElement | null {
            return document.querySelector('.selector__footer button');
        }

        afterEach(() => document.querySelectorAll('.cdk-overlay-container').forEach((node) => node.remove()));

        it('is not offered unless a label is given', () => {
            openWithClear(null, 1);

            expect(clearButton()).toBeNull();
        });

        it('empties the value under the list, for the form and the listeners, and closes the panel', () => {
            const fixture = openWithClear('Clear', 2);
            const changes: unknown[] = [];
            const emitted: unknown[] = [];
            fixture.componentInstance.registerOnChange((value) => changes.push(value));
            fixture.componentInstance.changed.subscribe((value) => emitted.push(value));

            expect(clearButton()!.textContent!.trim()).toBe('Clear');
            clearButton()!.click();
            fixture.detectChanges();

            expect(changes).toEqual([null]);
            expect(emitted).toEqual([null]);
            expect(fixture.componentInstance.open()).toBe(false);
            const trigger = (fixture.nativeElement as HTMLElement).querySelector('.selector__btn')!;
            expect(trigger.textContent!.trim()).toBe('Select option');
        });

        it('is disabled while nothing is picked', () => {
            openWithClear('Clear', null);

            expect(clearButton()!.disabled).toBe(true);
        });
    });
});
