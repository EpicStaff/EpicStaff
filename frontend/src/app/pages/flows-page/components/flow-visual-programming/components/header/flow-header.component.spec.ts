import { provideHttpClient } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { ActionCode, ResourceCode } from '@shared/models';

import { GraphDto } from '../../../../../../features/flows/models/graph.model';
import { PermissionRequirement, PermissionsService } from '../../../../../../services/auth/permissions.service';
import { ProfileService } from '../../../../../../services/auth/profile.service';
import { ConfigService } from '../../../../../../services/config';
import { EditorActionId } from '../../../../../../visual-programming/core/keymap/editor-actions';
import { FlowReadOnlyService } from '../../../../../../visual-programming/services/flow-readonly.service';
import { KeymapService } from '../../../../../../visual-programming/services/keymap.service';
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

    function render(granted: ActionCode[], graph?: GraphDto, saveStatus: FlowSaveStatus | null = null): HTMLElement {
        const can = (resource: ResourceCode, action: ActionCode): boolean =>
            resource === ResourceCode.Flows && granted.includes(action);
        TestBed.configureTestingModule({
            imports: [FlowHeaderComponent],
            providers: [
                provideRouter([]),
                provideHttpClient(),
                provideHttpClientTesting(),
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
        fixture.componentInstance.graph = graph;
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

    // The role's Export and Update reach only a flow without its own actions; the Export / Import menu needs either.
    it.each([
        [
            'the flow allows Run though the role does not',
            [ActionCode.Read],
            [ActionCode.Read, ActionCode.Use],
            true,
            false,
        ],
        [
            'the flow refuses Run, Export and Edit though the role allows them',
            [ActionCode.Read, ActionCode.Use, ActionCode.Export, ActionCode.Update],
            [ActionCode.Read],
            false,
            false,
        ],
        [
            'the flow allows Export though the role does not',
            [ActionCode.Read, ActionCode.Use],
            [ActionCode.Read, ActionCode.Use, ActionCode.Export],
            true,
            true,
        ],
        [
            'a flow without its own actions, the role allowing Run',
            [ActionCode.Read, ActionCode.Use],
            undefined,
            true,
            false,
        ],
        ['a flow without its own actions, the role refusing Run', [ActionCode.Read], undefined, false, false],
    ])(
        'with %s, Run, Get cURL, Export / Import and their keys follow that one flow',
        (_case, roleActions, flowActions, canRun, canExportImport) => {
            const graph = { id: 7, name: 'Flow X', entity_actions_allowed: flowActions } as GraphDto;
            const host = render(roleActions, graph);
            TestBed.inject(FlowReadOnlyService).bindOpenFlow(signal(graph));

            expect(host.querySelector('.run-button') !== null).toBe(canRun);
            expect(host.querySelector('.get-curl-button') !== null).toBe(canRun);
            const unavailable = TestBed.inject(KeymapService).unavailableActionIds();
            expect(
                ['flow.run', 'flow.curl', 'flow.stop-session', 'flow.export-import'].map((id) =>
                    unavailable.has(id as EditorActionId)
                )
            ).toEqual([!canRun, !canRun, !canRun, !canExportImport]);
        }
    );
    it.each<[FlowSaveStatus, string, string, boolean]>([
        ['saved', 'Saved', 'accent', false],
        ['saving', 'Saving…', 'info', true],
        ['unsaved', 'Unsaved changes', 'neutral', false],
        ['reconnecting', 'Reconnecting…', 'neutral', false],
        ['connection-lost', 'Connection lost', 'orange', false],
    ])('shows the %s save status as "%s" in the %s tone, spinning: %s', (saveStatus, label, tone, spins) => {
        const badge = render([ActionCode.Read], undefined, saveStatus).querySelector('.save-status .status-badge')!;

        expect(badge.querySelector('.status-badge__label')?.textContent?.trim()).toBe(label);
        expect(badge.classList).toContain(`status-badge--${tone}`);
        expect(badge.querySelector('.save-status__spinner') !== null).toBe(spins);
    });
});
