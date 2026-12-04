import { ComponentFixture, TestBed } from '@angular/core/testing';
import { ActionCode, ResourceCode } from '@shared/models';

import { PermissionsService } from '../../../../../services/auth/permissions.service';
import { FlowMenuAction, FlowMenuComponent, FlowMenuSelection } from './flow-menu.component';

interface Rendered {
    fixture: ComponentFixture<FlowMenuComponent>;
    host: HTMLElement;
    emitted: FlowMenuSelection[];
}

function render(
    can: (resource: ResourceCode, action: ActionCode) => boolean,
    flow: { entity_actions_allowed?: ActionCode[] } = {}
): Rendered {
    TestBed.configureTestingModule({
        providers: [{ provide: PermissionsService, useValue: { can } }],
    });
    const fixture = TestBed.createComponent(FlowMenuComponent);
    fixture.componentRef.setInput('flow', flow);
    const emitted: FlowMenuSelection[] = [];
    fixture.componentInstance.actionSelected.subscribe((selection) => emitted.push(selection));
    fixture.detectChanges();
    return { fixture, host: fixture.nativeElement as HTMLElement, emitted };
}

function menuButton(host: HTMLElement): HTMLButtonElement {
    return host.querySelector<HTMLButtonElement>('.menu-button')!;
}

function openMenu({ fixture, host }: Rendered): void {
    menuButton(host).click();
    fixture.detectChanges();
}

function menuItems(host: HTMLElement): HTMLElement[] {
    return Array.from(host.querySelectorAll<HTMLElement>('.context-menu .menu-item'));
}

function itemLabels(host: HTMLElement): string[] {
    return menuItems(host).map((item) => item.textContent?.trim() ?? '');
}

describe('FlowMenuComponent "View details" item', () => {
    it('sits after Export, followed only by "Who has access" and Delete', () => {
        const rendered = render(() => true);
        openMenu(rendered);

        expect(itemLabels(rendered.host)).toEqual([
            'View sessions',
            'Run',
            'Edit',
            'Copy',
            'Export',
            'View details',
            'Who has access',
            'Delete',
        ]);
    });

    it("emits each item's own action", () => {
        const expected: Record<string, FlowMenuAction> = {
            'View sessions': 'viewSessions',
            Run: 'run',
            Edit: 'rename',
            Copy: 'copy',
            Export: 'export',
            'View details': 'viewDetails',
            'Who has access': 'whoHasAccess',
            Delete: 'delete',
        };
        const rendered = render(() => true);

        for (const label of Object.keys(expected)) {
            openMenu(rendered);
            menuItems(rendered.host)
                .find((item) => item.textContent?.trim() === label)!
                .click();
            rendered.fixture.detectChanges();
        }

        expect(rendered.emitted.map((selection) => selection.action)).toEqual(Object.values(expected));
    });

    it('emits viewDetails with the ⋮ button as the trigger, and closes the menu', () => {
        const rendered = render(() => true);
        openMenu(rendered);

        menuItems(rendered.host)
            .find((item) => item.textContent?.trim() === 'View details')!
            .click();
        rendered.fixture.detectChanges();

        // The dialog closes back to the ⋮ button: the clicked item is destroyed with the menu.
        expect(rendered.emitted).toEqual([{ action: 'viewDetails', trigger: menuButton(rendered.host) }]);
        expect(menuItems(rendered.host)).toHaveLength(0);
    });
});

describe('FlowMenuComponent "Run" item', () => {
    it('is offered to a user who can run flows', () => {
        const rendered = render((resource, action) => resource === ResourceCode.Flows && action === ActionCode.Use);
        openMenu(rendered);

        expect(itemLabels(rendered.host)).toEqual(['View sessions', 'Run', 'View details']);
    });

    it('is hidden from a user who cannot run flows, leaving every other item', () => {
        const rendered = render((_resource, action) => action !== ActionCode.Use);
        openMenu(rendered);

        expect(itemLabels(rendered.host)).toEqual([
            'View sessions',
            'Edit',
            'Copy',
            'Export',
            'View details',
            'Who has access',
            'Delete',
        ]);
    });
});

describe('FlowMenuComponent items by the actions on this flow', () => {
    it.each([
        {
            case: 'without Edit hides Edit',
            actions: [ActionCode.Read, ActionCode.Use, ActionCode.Export, ActionCode.Delete],
            items: ['View sessions', 'Run', 'Copy', 'Export', 'View details', 'Who has access', 'Delete'],
        },
        {
            case: 'with only Edit shows Edit and no other item of its own',
            actions: [ActionCode.Read, ActionCode.Update],
            items: ['View sessions', 'Edit', 'Copy', 'View details', 'Who has access'],
        },
    ])('a flow $case, though the role grants every action on flows', ({ actions, items }) => {
        const rendered = render(() => true, { entity_actions_allowed: actions });
        openMenu(rendered);

        expect(itemLabels(rendered.host)).toEqual(items);
    });
});

describe('FlowMenuComponent "Who has access" item', () => {
    it.each([
        {
            case: 'is offered on a flow the user can view, to a user who can read roles',
            can: (): boolean => true,
            flow: { entity_actions_allowed: [ActionCode.Read] },
            shown: true,
        },
        {
            case: 'is hidden from a user who cannot read roles',
            can: (resource: ResourceCode): boolean => resource !== ResourceCode.Roles,
            flow: { entity_actions_allowed: [ActionCode.Read] },
            shown: false,
        },
        {
            case: 'is hidden on a flow the user cannot view',
            can: (): boolean => true,
            flow: { entity_actions_allowed: [] },
            shown: false,
        },
    ])('$case', ({ can, flow, shown }) => {
        const rendered = render(can, flow);
        openMenu(rendered);

        expect(itemLabels(rendered.host).includes('Who has access')).toBe(shown);
    });
});
