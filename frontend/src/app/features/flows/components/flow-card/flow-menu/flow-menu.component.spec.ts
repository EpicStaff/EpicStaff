import { ComponentFixture, TestBed } from '@angular/core/testing';
import { ActionCode, ResourceCode } from '@shared/models';

import { PermissionsService } from '../../../../../services/auth/permissions.service';
import { FlowMenuComponent } from './flow-menu.component';

function openMenuLabels(
    can: (resource: ResourceCode, action: ActionCode) => boolean,
    flow: { entity_actions_allowed?: ActionCode[] } = {}
): string[] {
    TestBed.configureTestingModule({
        providers: [{ provide: PermissionsService, useValue: { can } }],
    });
    const fixture: ComponentFixture<FlowMenuComponent> = TestBed.createComponent(FlowMenuComponent);
    fixture.componentRef.setInput('flow', flow);
    fixture.detectChanges();
    const host = fixture.nativeElement as HTMLElement;
    host.querySelector<HTMLButtonElement>('.menu-button')!.click();
    fixture.detectChanges();
    return Array.from(host.querySelectorAll<HTMLElement>('.context-menu .menu-item')).map(
        (item) => item.textContent?.trim() ?? ''
    );
}

describe('FlowMenuComponent permission gating', () => {
    it('offers Run, and nothing that changes the flow, to a user who can only run flows', () => {
        expect(
            openMenuLabels((resource, action) => resource === ResourceCode.Flows && action === ActionCode.Use)
        ).toEqual(['View sessions', 'Run', 'View details']);
    });

    it('hides Run from a user who cannot run flows, leaving every other item', () => {
        expect(openMenuLabels((_resource, action) => action !== ActionCode.Use)).toEqual([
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
        expect(openMenuLabels(() => true, { entity_actions_allowed: actions })).toEqual(items);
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
        expect(openMenuLabels(can, flow).includes('Who has access')).toBe(shown);
    });
});
