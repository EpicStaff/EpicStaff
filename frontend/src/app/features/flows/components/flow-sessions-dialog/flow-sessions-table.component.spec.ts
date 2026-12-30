import { CommonModule } from '@angular/common';
import { provideHttpClient } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { CUSTOM_ELEMENTS_SCHEMA } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { MatTooltip } from '@angular/material/tooltip';
import { By } from '@angular/platform-browser';
import { provideRouter } from '@angular/router';
import { StatusBadgeComponent } from '@shared/components';
import { HasPermissionDirective, TooltipOnOverflowDirective } from '@shared/directives';
import { ActionCode, GraphSessionStatus, ResourceCode } from '@shared/models';
import { UserDatePipe } from '@shared/pipes';

import { PermissionsService } from '../../../../services/auth/permissions.service';
import { GraphSessionLight, SessionTrigger } from '../../services/flows-sessions.service';
import { FlowSessionTypeFilterDropdownComponent } from './flow-session-type-filter-dropdown.component';
import { FlowSessionsTableComponent } from './flow-sessions-table.component';

function session(id: number, trigger: SessionTrigger | null): GraphSessionLight {
    return {
        id,
        graph_id: 3,
        graph_name: 'Orders',
        status: GraphSessionStatus.ENDED,
        status_updated_at: '2026-10-01T10:00:00Z',
        created_at: '2026-10-01T10:00:00Z',
        finished_at: '2026-10-01T10:01:00Z',
        trigger,
    };
}

function webhookTrigger(isTestRun: boolean): SessionTrigger {
    return { trigger_type: 'webhook', trigger_id: 1, is_test_run: isTestRun };
}

function render(sessions: GraphSessionLight[]): ComponentFixture<FlowSessionsTableComponent> {
    const fixture = TestBed.createComponent(FlowSessionsTableComponent);
    fixture.componentRef.setInput('sessions', sessions);
    fixture.detectChanges();
    return fixture;
}

describe('FlowSessionsTableComponent stop button', () => {
    function renderRunningSession(canRun: boolean): HTMLElement {
        TestBed.configureTestingModule({
            providers: [
                provideRouter([]),
                provideHttpClient(),
                provideHttpClientTesting(),
                {
                    provide: PermissionsService,
                    useValue: {
                        can: (resource: ResourceCode, action: ActionCode) =>
                            canRun && resource === ResourceCode.Flows && action === ActionCode.Use,
                        canAny: () => false,
                    } as unknown as PermissionsService,
                },
            ],
        });
        TestBed.overrideComponent(FlowSessionsTableComponent, {
            set: {
                imports: [CommonModule, HasPermissionDirective, FlowSessionTypeFilterDropdownComponent, UserDatePipe],
                schemas: [CUSTOM_ELEMENTS_SCHEMA],
            },
        });
        const running = { ...session(4, webhookTrigger(false)), status: GraphSessionStatus.RUNNING };
        return render([running]).nativeElement as HTMLElement;
    }

    it.each([
        ['offers Stop on a running session to a user who can run flows', true, 1],
        ['hides Stop from a user who cannot run flows', false, 0],
    ])('%s', (_case, canRun, stopButtons) => {
        expect(renderRunningSession(canRun).querySelectorAll('app-stop-button')).toHaveLength(stopButtons);
    });
});

describe('FlowSessionsTableComponent started-by-flow link', () => {
    beforeEach(() =>
        vi.stubGlobal(
            'ResizeObserver',
            class {
                observe(): void {}
                unobserve(): void {}
                disconnect(): void {}
            }
        )
    );
    afterEach(() => {
        vi.restoreAllMocks();
        vi.unstubAllGlobals();
    });

    it('shows a cut flow name in a tooltip on the link itself, which a keyboard can reach', async () => {
        vi.spyOn(HTMLElement.prototype, 'scrollWidth', 'get').mockReturnValue(200);
        vi.spyOn(HTMLElement.prototype, 'clientWidth', 'get').mockReturnValue(100);
        TestBed.configureTestingModule({
            providers: [
                provideRouter([]),
                provideHttpClient(),
                provideHttpClientTesting(),
                {
                    provide: PermissionsService,
                    useValue: { can: () => false, canAny: () => false } as unknown as PermissionsService,
                },
            ],
        });
        TestBed.overrideComponent(FlowSessionsTableComponent, {
            set: {
                imports: [
                    CommonModule,
                    HasPermissionDirective,
                    FlowSessionTypeFilterDropdownComponent,
                    UserDatePipe,
                    MatTooltip,
                    TooltipOnOverflowDirective,
                    StatusBadgeComponent,
                ],
                schemas: [CUSTOM_ELEMENTS_SCHEMA],
            },
        });
        const fixture = render([
            session(5, {
                trigger_type: 'dispatched_by_flow',
                trigger_id: 12,
                is_test_run: false,
                triggered_by_session_graph_id: 7,
                triggered_by_session_graph_name: 'Parent flow',
            }),
        ]);
        await new Promise<void>((resolve) => requestAnimationFrame(() => resolve()));

        const link = fixture.debugElement.query(By.css('a.trigger-link'));
        const linkTooltip = link.injector.get(MatTooltip, null, { self: true });
        expect(linkTooltip?.message).toContain('Parent flow');
        expect(linkTooltip?.disabled).toBe(false);
        const label = link.query(By.css('.status-badge__label'));
        expect(label.injector.get(MatTooltip, null, { self: true })).toBeNull();
    });
});
