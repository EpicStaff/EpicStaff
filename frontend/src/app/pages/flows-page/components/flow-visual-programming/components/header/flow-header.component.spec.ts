import { provideHttpClient } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { MatTooltip } from '@angular/material/tooltip';
import { By } from '@angular/platform-browser';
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

describe('FlowHeaderComponent', () => {
    let fixture: ComponentFixture<FlowHeaderComponent>;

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

        TestBed.configureTestingModule({
            imports: [FlowHeaderComponent],
            providers: [
                provideRouter([]),
                provideHttpClient(),
                provideHttpClientTesting(),
                {
                    provide: PermissionsService,
                    useValue: {
                        can: () => true,
                        canAny: () => true,
                        meets: () => true,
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

        fixture = TestBed.createComponent(FlowHeaderComponent);
        fixture.componentRef.setInput('isPreviewMode', true);
        fixture.detectChanges();
    });

    afterEach(() => {
        vi.unstubAllGlobals();
    });

    function tooltipHostOf(buttonSelector: string): HTMLElement {
        const button = fixture.nativeElement.querySelector(buttonSelector) as HTMLButtonElement;
        expect(button.disabled).toBe(true);
        const host = button.parentElement as HTMLElement;
        expect(host.classList).toContain('tooltip-host');
        return host;
    }

    it.each([
        ['.sessions-button', 'Exit preview mode to view sessions'],
        ['.get-curl-button', 'Exit preview mode to get the cURL command'],
        ['.save-split-btn__main', 'Exit preview mode to save'],
        ['.save-split-btn__chevron', 'Exit preview mode to save'],
        ['.run-button', 'Exit preview mode to run the flow'],
    ])('in preview, the disabled %s has a hoverable tooltip host', (buttonSelector, message) => {
        const host = tooltipHostOf(buttonSelector);
        const tooltipHost = fixture.debugElement
            .queryAll(By.directive(MatTooltip))
            .find((debugElement) => debugElement.nativeElement === host);
        const tooltip = tooltipHost!.injector.get(MatTooltip);
        const showSpy = vi.spyOn(tooltip, 'show');

        host.dispatchEvent(new MouseEvent('mouseenter'));

        expect(tooltip.message).toBe(message);
        expect(showSpy).toHaveBeenCalled();
        // The disabled button lets the pointer through (proves the component styles are applied here)...
        expect(getComputedStyle(host.querySelector(buttonSelector)!).pointerEvents).toBe('none');
        // ...while the tooltip host and its container stay hoverable.
        expect(getComputedStyle(host).pointerEvents).not.toBe('none');
        expect(getComputedStyle(host.closest('.save-split-btn') ?? host).pointerEvents).not.toBe('none');
    });

    it('spells cURL in the button label', () => {
        const label = fixture.nativeElement.querySelector('.get-curl-button .btn-label') as HTMLElement;

        expect(label.textContent?.trim()).toBe('Get cURL');
    });
});

describe('FlowHeaderComponent Run and Get cURL buttons', () => {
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

    let fixture: ComponentFixture<FlowHeaderComponent>;

    function render(granted: ActionCode[], graph?: GraphDto): HTMLElement {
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
        fixture = TestBed.createComponent(FlowHeaderComponent);
        fixture.componentInstance.graph = graph;
        fixture.detectChanges();
        return fixture.nativeElement as HTMLElement;
    }

    function tooltips(): string[] {
        return fixture.debugElement
            .queryAll(By.directive(MatTooltip))
            .map((debugElement) => debugElement.injector.get(MatTooltip).message);
    }

    it('are shown to a user who can run flows, even without edit rights', () => {
        const host = render([ActionCode.Read, ActionCode.Use]);

        expect(host.querySelector('.run-button')).not.toBeNull();
        expect(host.querySelector('.get-curl-button')).not.toBeNull();
        expect(host.querySelector('.save-split-btn')).toBeNull();
    });

    it('name their keys in the tooltips, as do the other header buttons', () => {
        render([ActionCode.Read, ActionCode.Update, ActionCode.Use]);

        expect(tooltips()).toEqual(
            expect.arrayContaining([
                'Sessions (Alt + S)',
                'Get cURL (Alt + K)',
                'Open chat (Alt + C)',
                'Save (Ctrl + S)',
                'Run (Ctrl + Enter)',
            ])
        );
    });

    it('are hidden from a user who cannot run flows, while their edit controls stay', () => {
        const host = render([ActionCode.Read, ActionCode.Update]);

        expect(host.querySelector('.run-button')).toBeNull();
        expect(host.querySelector('.get-curl-button')).toBeNull();
        expect(host.querySelector('.save-split-btn')).not.toBeNull();
    });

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
});
