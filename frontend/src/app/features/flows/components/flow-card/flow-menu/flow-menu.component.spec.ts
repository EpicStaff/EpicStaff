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
            'Delete',
        ]);
    });
});

describe('FlowMenuComponent items by the actions on this flow', () => {
    it.each([
        {
            case: 'without Edit hides Edit',
            actions: [ActionCode.Read, ActionCode.Use, ActionCode.Export, ActionCode.Delete],
            items: ['View sessions', 'Run', 'Copy', 'Export', 'View details', 'Delete'],
        },
        {
            case: 'with only Edit shows Edit and no other item of its own',
            actions: [ActionCode.Read, ActionCode.Update],
            items: ['View sessions', 'Edit', 'Copy', 'View details'],
        },
    ])('a flow $case, though the role grants every action on flows', ({ actions, items }) => {
        expect(openMenuLabels(() => true, { entity_actions_allowed: actions })).toEqual(items);
    });
});
