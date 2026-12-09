import { ComponentFixture, TestBed } from '@angular/core/testing';
import { ActionCode, ResourceCode } from '@shared/models';

import { PermissionsService } from '../../../../../services/auth/permissions.service';
import { FlowMenuComponent } from './flow-menu.component';

function openMenuLabels(can: (resource: ResourceCode, action: ActionCode) => boolean): string[] {
    TestBed.configureTestingModule({
        providers: [{ provide: PermissionsService, useValue: { can } }],
    });
    const fixture: ComponentFixture<FlowMenuComponent> = TestBed.createComponent(FlowMenuComponent);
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
