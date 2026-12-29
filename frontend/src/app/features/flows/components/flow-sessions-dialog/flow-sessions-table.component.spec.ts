import { CommonModule } from '@angular/common';
import { provideHttpClient } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { CUSTOM_ELEMENTS_SCHEMA } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { MatTooltip } from '@angular/material/tooltip';
import { By } from '@angular/platform-browser';
import { provideRouter } from '@angular/router';
import { StatusBadgeComponent } from '@shared/components';
import { HasEntityActionDirective, TooltipOnOverflowDirective } from '@shared/directives';
import { ActionCode, GraphSessionStatus, ResourceCode } from '@shared/models';
import { UserDatePipe } from '@shared/pipes';

import { PermissionsService } from '../../../../services/auth/permissions.service';
import { GraphDto } from '../../models/graph.model';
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

describe('FlowSessionsTableComponent per-session actions', () => {
    /** Renders one running session; `flowActions` are the shown flow's own actions (none: rows of many flows). */
    function renderRunningSession(roleActions: ActionCode[], flowActions?: ActionCode[]): HTMLElement {
        TestBed.configureTestingModule({
            providers: [
                provideRouter([]),
                provideHttpClient(),
                provideHttpClientTesting(),
                {
                    provide: PermissionsService,
                    useValue: {
                        can: (resource: ResourceCode, action: ActionCode) =>
                            resource === ResourceCode.Flows && roleActions.includes(action),
                    } as unknown as PermissionsService,
                },
            ],
        });
        TestBed.overrideComponent(FlowSessionsTableComponent, {
            set: {
                imports: [CommonModule, HasEntityActionDirective, FlowSessionTypeFilterDropdownComponent, UserDatePipe],
                schemas: [CUSTOM_ELEMENTS_SCHEMA],
            },
        });
        const running = { ...session(4, webhookTrigger(false)), status: GraphSessionStatus.RUNNING };
        const fixture = TestBed.createComponent(FlowSessionsTableComponent);
        fixture.componentRef.setInput('sessions', [running]);
        if (flowActions) {
            fixture.componentRef.setInput('flow', {
                id: 3,
                name: 'Orders',
                entity_actions_allowed: flowActions,
            } as GraphDto);
        }
        fixture.detectChanges();
        return fixture.nativeElement as HTMLElement;
    }

    const { Read, Update, Delete, Use, Export } = ActionCode;

    it.each<[string, ActionCode[], ActionCode[] | undefined, number]>([
        ["offers Stop on the flow's sessions when the flow allows Run, though the role doesn't", [], [Read, Use], 1],
        ["hides Stop when the flow doesn't allow Run, though the role does", [Use], [Read], 0],
        ['asks the role on rows of many flows: allowed', [Use], undefined, 1],
        ['asks the role on rows of many flows: denied', [], undefined, 0],
    ])('%s', (_case, roleActions, flowActions, stopButtons) => {
        expect(renderRunningSession(roleActions, flowActions).querySelectorAll('app-stop-button')).toHaveLength(
            stopButtons
        );
    });

    it.each<[string, ActionCode[], ActionCode[] | undefined, boolean]>([
        ['selects to delete with Delete on the flow, though the role has neither', [], [Read, Delete], true],
        ['selects to export with Export on the flow', [], [Read, Export], true],
        ["doesn't select when the flow allows neither, though the role allows both", [Delete, Export], [Read], false],
        ['asks the role on rows of many flows', [Delete], undefined, true],
        ["doesn't select with only Edit on the flow, since deleting needs Delete", [], [Read, Update], false],
    ])('%s', (_case, roleActions, flowActions, selectable) => {
        const host = renderRunningSession(roleActions, flowActions);
        expect(host.querySelector('#select-all-checkbox') !== null).toBe(selectable);
        expect(host.querySelector('td.col-select') !== null).toBe(selectable);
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
                    HasEntityActionDirective,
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
