import { ComponentFixture, TestBed } from '@angular/core/testing';
import { ActionCode, ResourceCode } from '@shared/models';

import { ExplorerMenuItem } from '../explorer/explorer-context-menu/explorer-menu.model';
import { DetailMenuComponent } from './detail-menu.component';

const EXPORT_ITEM: ExplorerMenuItem = {
    id: 'export',
    label: 'Export',
    resource: ResourceCode.Agents,
    action: ActionCode.Export,
};

describe('DetailMenuComponent', () => {
    let fixture: ComponentFixture<DetailMenuComponent>;
    let host: HTMLElement;
    let picked: { action: string; trigger: HTMLElement }[];

    function render(items: ExplorerMenuItem[]): void {
        fixture = TestBed.createComponent(DetailMenuComponent);
        fixture.componentRef.setInput('items', items);
        host = fixture.nativeElement as HTMLElement;
        picked = [];
        fixture.componentInstance.action.subscribe((event) => picked.push(event));
        fixture.detectChanges();
    }

    const moreButton = () => host.querySelector<HTMLButtonElement>('button[aria-haspopup="menu"]');
    const menu = () => host.querySelector<HTMLElement>('[role="menu"]');

    it('shows no ⋮ while there is nothing the user may pick', () => {
        render([]);

        expect(moreButton()).toBeNull();
    });

    it.each([
        {
            way: 'Escape',
            close: () =>
                document.activeElement!.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true })),
            actions: [],
        },
        {
            way: 'a click outside',
            close: () => host.querySelector<HTMLElement>('.explorer-menu__overlay')!.click(),
            actions: [],
        },
        {
            way: 'picking an item',
            close: () => host.querySelector<HTMLElement>('[role="menuitem"]')!.click(),
            actions: ['export'],
        },
    ])('closes on $way and gives the focus back to the ⋮', ({ close, actions }) => {
        render([EXPORT_ITEM]);
        moreButton()!.click();
        // Opening moves the focus in an after-render effect, which runs on an application tick.
        TestBed.tick();
        expect(menu()!.contains(document.activeElement)).toBe(true);

        close();
        fixture.detectChanges();

        expect(menu()).toBeNull();
        expect(document.activeElement).toBe(moreButton());
        expect(picked.map((event) => event.action)).toEqual(actions);
    });
});
