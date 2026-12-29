import { signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { ActionCode, ResourceCode } from '@shared/models';

import { PermissionRequirement, PermissionsService } from '../../../../../../services/auth/permissions.service';
import { ProfileService } from '../../../../../../services/auth/profile.service';
import { ConfigService } from '../../../../../../services/config';
import { FlowHeaderComponent } from './flow-header.component';
import { FlowSaveStatus } from './flow-save-status.model';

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

    function render(granted: ActionCode[], saveStatus: FlowSaveStatus | null = null): HTMLElement {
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
        fixture.componentRef.setInput('saveStatus', saveStatus);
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

    it.each<[FlowSaveStatus, string, string, boolean]>([
        ['saved', 'Saved', 'accent', false],
        ['saving', 'Saving…', 'info', true],
        ['unsaved', 'Unsaved changes', 'neutral', false],
        ['reconnecting', 'Reconnecting…', 'neutral', false],
        ['connection-lost', 'Connection lost', 'orange', false],
    ])('shows the %s save status as "%s" in the %s tone, spinning: %s', (saveStatus, label, tone, spins) => {
        const badge = render([ActionCode.Read], saveStatus).querySelector('.save-status .status-badge')!;

        expect(badge.querySelector('.status-badge__label')?.textContent?.trim()).toBe(label);
        expect(badge.classList).toContain(`status-badge--${tone}`);
        expect(badge.querySelector('.save-status__spinner') !== null).toBe(spins);
    });
});
