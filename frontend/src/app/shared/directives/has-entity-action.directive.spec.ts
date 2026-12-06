import { provideHttpClient } from '@angular/common/http';
import { Component, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { ActionCode, ResourceCode } from '@shared/models';

import { PermissionsService } from '../../services/auth/permissions.service';
import { ConfigService } from '../../services/config';
import { HasEntityActionDirective } from './has-entity-action.directive';

interface FlowItem {
    entity_actions_allowed?: ActionCode[];
}

@Component({
    imports: [HasEntityActionDirective],
    template: `<button *appHasEntityAction="[flow(), ActionCode.Update, ResourceCode.Flows]">Rename</button>`,
})
class HostComponent {
    readonly flow = signal<FlowItem>({ entity_actions_allowed: [ActionCode.Read, ActionCode.Update] });
    protected readonly ActionCode = ActionCode;
    protected readonly ResourceCode = ResourceCode;
}

describe('HasEntityActionDirective', () => {
    let host: HostComponent;

    beforeEach(() => {
        TestBed.configureTestingModule({
            providers: [provideHttpClient(), { provide: ConfigService, useValue: { apiUrl: '/api/' } }],
        });
        TestBed.inject(PermissionsService).setActivePermissions({
            org_id: 1,
            is_superadmin: false,
            role: null,
            permissions: { [ResourceCode.Flows]: [ActionCode.Read] } as Record<ResourceCode, ActionCode[]>,
        });
    });

    function renderButton(): () => HTMLButtonElement | null {
        const fixture = TestBed.createComponent(HostComponent);
        fixture.detectChanges();
        host = fixture.componentInstance;
        return () => {
            fixture.detectChanges();
            return (fixture.nativeElement as HTMLElement).querySelector('button');
        };
    }

    it('renders the template when the item lists the action and removes it when a new item does not', () => {
        const button = renderButton();
        expect(button()?.textContent).toBe('Rename');

        host.flow.set({ entity_actions_allowed: [ActionCode.Read] });
        expect(button()).toBeNull();

        host.flow.set({ entity_actions_allowed: [ActionCode.Update] });
        expect(button()?.textContent).toBe('Rename');
    });

    it('follows the type-level permission for an item without its own actions', () => {
        const button = renderButton();

        host.flow.set({});
        expect(button()).toBeNull();
    });
});
