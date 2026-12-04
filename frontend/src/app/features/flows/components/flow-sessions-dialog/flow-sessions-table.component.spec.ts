import { CommonModule } from '@angular/common';
import { CUSTOM_ELEMENTS_SCHEMA } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { MatTooltip } from '@angular/material/tooltip';
import { provideRouter, RouterLink } from '@angular/router';
import { HasPermissionDirective, TooltipOnOverflowDirective } from '@shared/directives';
import { ActionCode, GraphSessionStatus, ResourceCode } from '@shared/models';

import { PermissionsService } from '../../../../services/auth/permissions.service';
import { GraphSessionLight, SessionRunType, SessionTrigger } from '../../services/flows-sessions.service';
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

function render(sessions: GraphSessionLight[], showFlowName = false): ComponentFixture<FlowSessionsTableComponent> {
    const fixture = TestBed.createComponent(FlowSessionsTableComponent);
    fixture.componentRef.setInput('sessions', sessions);
    fixture.componentRef.setInput('showFlowName', showFlowName);
    fixture.detectChanges();
    return fixture;
}

function headerClasses(fixture: ComponentFixture<FlowSessionsTableComponent>): string[] {
    return Array.from((fixture.nativeElement as HTMLElement).querySelectorAll('thead th')).map(
        (header) => header.className
    );
}

describe('FlowSessionsTableComponent type column', () => {
    beforeEach(() => {
        TestBed.configureTestingModule({
            providers: [
                provideRouter([]),
                {
                    provide: PermissionsService,
                    useValue: { can: () => false, canAny: () => false } as unknown as PermissionsService,
                },
            ],
        });
        // The other dropdowns and the preview pull in their own services; the type column is under test.
        TestBed.overrideComponent(FlowSessionsTableComponent, {
            set: {
                imports: [CommonModule, HasPermissionDirective, FlowSessionTypeFilterDropdownComponent],
                schemas: [CUSTOM_ELEMENTS_SCHEMA],
            },
        });
    });

    it('places the Type column between ID and Status, with and without the flow name column', () => {
        expect(headerClasses(render([])).slice(0, 3)).toEqual(['col-id', 'col-type', 'col-status']);
        expect(headerClasses(render([], true)).slice(0, 4)).toEqual(['col-id', 'col-type', 'col-status', 'col-flow']);
    });

    it('renders Test for test runs and Live for live runs and sessions without a trigger', () => {
        const fixture = render([session(3, webhookTrigger(true)), session(2, webhookTrigger(false)), session(1, null)]);

        const typeCells = Array.from((fixture.nativeElement as HTMLElement).querySelectorAll('td.col-type'));
        expect(typeCells.map((cell) => cell.textContent?.trim())).toEqual(['Test', 'Live', 'Live']);
        expect(typeCells.map((cell) => cell.classList.contains('col-type--live'))).toEqual([false, true, true]);
    });

    it('keeps only the trigger chip in the Trigger column', () => {
        const fixture = render([session(2, webhookTrigger(true))]);

        const triggerCell = (fixture.nativeElement as HTMLElement).querySelector('td.col-trigger');
        expect(triggerCell?.textContent?.trim()).toBe('Webhook');
        expect(triggerCell?.querySelector('app-test-run-chip')).toBeNull();
    });

    it('spans the empty state across every column, including Type', () => {
        const fixture = render([]);
        fixture.componentRef.setInput('showEmptyState', true);
        fixture.detectChanges();

        const emptyCell = (fixture.nativeElement as HTMLElement).querySelector('tbody td');
        expect(emptyCell?.getAttribute('colspan')).toBe(String(headerClasses(fixture).length));
    });

    it('re-emits the Type filter selection', () => {
        const fixture = render([]);
        const emitted: SessionRunType[][] = [];
        fixture.componentInstance.runTypeFilterChange.subscribe((value) => emitted.push(value));

        const dropdown = fixture.debugElement.query(
            (element) => element.componentInstance instanceof FlowSessionTypeFilterDropdownComponent
        ).componentInstance as FlowSessionTypeFilterDropdownComponent;
        dropdown.valueChange.emit(['test']);

        expect(emitted).toEqual([['test']]);
    });
});

describe('FlowSessionsTableComponent stop button', () => {
    function renderRunningSession(canRun: boolean): HTMLElement {
        TestBed.configureTestingModule({
            providers: [
                provideRouter([]),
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
                imports: [CommonModule, HasPermissionDirective, FlowSessionTypeFilterDropdownComponent],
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

describe('FlowSessionsTableComponent dispatched trigger', () => {
    let tableFixture: ComponentFixture<FlowSessionsTableComponent>;

    // jsdom has no ResizeObserver; the overflow tooltip directive needs it to exist.
    class ResizeObserverStub {
        observe(): void {}
        unobserve(): void {}
        disconnect(): void {}
    }
    beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
    afterEach(() => vi.unstubAllGlobals());

    function renderTriggerCell(trigger: SessionTrigger): HTMLElement {
        TestBed.configureTestingModule({
            providers: [
                provideRouter([]),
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
                    RouterLink,
                    MatTooltip,
                    TooltipOnOverflowDirective,
                    HasPermissionDirective,
                    FlowSessionTypeFilterDropdownComponent,
                ],
                schemas: [CUSTOM_ELEMENTS_SCHEMA],
            },
        });
        tableFixture = render([session(8, trigger)]);
        return (tableFixture.nativeElement as HTMLElement).querySelector('td.col-trigger') as HTMLElement;
    }

    it('links to the session that started this one', () => {
        const cell = renderTriggerCell({
            trigger_type: 'dispatched_by_flow',
            trigger_id: 12,
            triggered_by_session_graph_id: 7,
            triggered_by_session_graph_name: 'Parent flow',
        });

        expect(cell.querySelector('a')?.getAttribute('href')).toBe('/graph/7/session/12');
    });

    it('hands a plain click to the host instead of following the link, and leaves a ctrl-click to the browser', () => {
        const cell = renderTriggerCell({
            trigger_type: 'dispatched_by_flow',
            trigger_id: 12,
            triggered_by_session_graph_id: 7,
            triggered_by_session_graph_name: 'Parent flow',
        });
        const link = cell.querySelector('a')!;
        const plain = new MouseEvent('click', { bubbles: true, cancelable: true });
        const withCtrl = new MouseEvent('click', { bubbles: true, cancelable: true, ctrlKey: true });
        const opened: unknown[] = [];
        tableFixture.componentInstance.viewStartingSession.subscribe((ref) => opened.push(ref));

        // Runs after the link's own handler; stops jsdom from really navigating on the ctrl-click.
        const preventedByLink: boolean[] = [];
        cell.addEventListener('click', (event) => {
            preventedByLink.push(event.defaultPrevented);
            event.preventDefault();
        });

        link.dispatchEvent(withCtrl);
        expect(preventedByLink).toEqual([false]);
        expect(opened).toEqual([]);

        link.dispatchEvent(plain);
        expect(preventedByLink).toEqual([false, true]);
        expect(opened).toEqual([{ graphId: 7, sessionId: 12 }]);
    });

    it('shows no link when the starting session is not visible', () => {
        const cell = renderTriggerCell({
            trigger_type: 'dispatched_by_flow',
            trigger_id: 12,
            triggered_by_session_graph_id: null,
            triggered_by_session_graph_name: null,
        });

        expect(cell.querySelector('a')).toBeNull();
    });
});
