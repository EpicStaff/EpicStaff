import { TestBed } from '@angular/core/testing';

import { GroupedPickerComponent, GroupedPickerGroup, GroupedPickerItem } from './grouped-picker.component';

const GROUPS: GroupedPickerGroup[] = [
    {
        id: 'fruit',
        name: 'Fruit',
        icon: 'logo',
        items: [
            { id: 1, name: 'apple' },
            { id: 2, name: 'old', disabled: true },
            { id: 3, name: 'elderberry' },
        ],
    },
    { id: 'nuts', name: 'Nuts', icon: 'logo', items: [{ id: 1, name: 'pecan' }] },
];

class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

function itemButton(name: string): HTMLButtonElement | undefined {
    return Array.from(document.querySelectorAll<HTMLButtonElement>('.cdk-overlay-container button')).find(
        (button) => button.textContent!.trim() === name
    );
}

describe('GroupedPickerComponent', () => {
    beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
    afterEach(() => vi.unstubAllGlobals());

    it('filters by group name, emits the picked item and keeps a disabled item unpickable', () => {
        const fixture = TestBed.createComponent(GroupedPickerComponent);
        fixture.componentRef.setInput('groups', GROUPS);
        const picked: GroupedPickerItem[] = [];
        fixture.componentInstance.picked.subscribe((item) => picked.push(item));
        fixture.detectChanges();
        (fixture.nativeElement as HTMLElement).querySelector<HTMLButtonElement>('button[aria-expanded]')!.click();
        fixture.detectChanges();

        expect(itemButton('old')!.disabled).toBe(true);

        const search = document.querySelector<HTMLInputElement>('input[aria-label="Search provider or model"]')!;
        search.value = 'NU';
        search.dispatchEvent(new Event('input'));
        fixture.detectChanges();
        expect(itemButton('apple')).toBeUndefined();

        itemButton('pecan')!.click();
        expect(picked).toEqual([{ id: 1, name: 'pecan' }]);
    });

    it.each([
        { query: 'ELDER', shown: ['elderberry'], hidden: ['apple', 'pecan'] },
        { query: 'fruit', shown: ['apple', 'elderberry'], hidden: ['pecan'] },
    ])('searching "$query" filters by item or group name', ({ query, shown, hidden }) => {
        const fixture = TestBed.createComponent(GroupedPickerComponent);
        fixture.componentRef.setInput('groups', GROUPS);
        fixture.detectChanges();
        (fixture.nativeElement as HTMLElement).querySelector<HTMLButtonElement>('button[aria-expanded]')!.click();
        fixture.detectChanges();

        const search = document.querySelector<HTMLInputElement>('input[aria-label="Search provider or model"]')!;
        search.value = query;
        search.dispatchEvent(new Event('input'));
        fixture.detectChanges();

        shown.forEach((name) => expect(itemButton(name)).toBeDefined());
        hidden.forEach((name) => expect(itemButton(name)).toBeUndefined());
    });
});
