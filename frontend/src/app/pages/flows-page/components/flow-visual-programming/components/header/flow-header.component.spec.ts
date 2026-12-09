import { signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { ActionCode, ResourceCode } from '@shared/models';

import { PermissionRequirement, PermissionsService } from '../../../../../../services/auth/permissions.service';
import { ProfileService } from '../../../../../../services/auth/profile.service';
import { ConfigService } from '../../../../../../services/config';
import { FlowHeaderComponent } from './flow-header.component';

describe('FlowHeaderComponent', () => {
    beforeEach(() => {
        // jsdom has no ResizeObserver; CollapseOnOverflowDirective needs one.
        vi.stubGlobal(
            'ResizeObserver',
            class {
                observe = vi.fn();
                unobserve = vi.fn();
                disconnect = vi.fn();
            }
        );
    });

    afterEach(() => {
        vi.unstubAllGlobals();
    });

    function render(granted: ActionCode[]): HTMLElement {
        const can = (resource: ResourceCode, action: ActionCode): boolean =>
            resource === ResourceCode.Flows && granted.includes(action);
        TestBed.configureTestingModule({
            imports: [FlowHeaderComponent],
            providers: [
                provideRouter([]),
                {
                    provide: PermissionsService,
                    useValue: {
                        can,
                        canAny: (resource: ResourceCode, actions: ActionCode[]) =>
                            actions.some((action) => can(resource, action)),
                        meets: (requirement: PermissionRequirement) =>
                            requirement.anyOf.some((action) => can(requirement.resource, action)),
                    } as unknown as PermissionsService,
                },
                {
                    provide: ProfileService,
                    useValue: {
                        currentUserSignal: signal(null),
                        shortcutSettings: signal(null),
                    } as unknown as ProfileService,
                },
                { provide: ConfigService, useValue: { apiUrl: '/api/' } as unknown as ConfigService },
            ],
        });
        const fixture = TestBed.createComponent(FlowHeaderComponent);
        fixture.detectChanges();
        return fixture.nativeElement as HTMLElement;
    }

    it.each([
        ['Use without Update', [ActionCode.Read, ActionCode.Use], true, false],
        ['Update without Use', [ActionCode.Read, ActionCode.Update], false, true],
    ])(
        'with %s, shows Run and Get cURL only to who can run and Save only to who can edit',
        (_case, granted, canRun, canSave) => {
            const host = render(granted);

            expect(host.querySelector('.run-button') !== null).toBe(canRun);
            expect(host.querySelector('.get-curl-button') !== null).toBe(canRun);
            expect(host.querySelector('.save-split-btn') !== null).toBe(canSave);
        }
    );
});
