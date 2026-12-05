import { CommonModule } from '@angular/common';
import { CUSTOM_ELEMENTS_SCHEMA } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { HasEntityActionDirective } from '@shared/directives';
import { ActionCode, GraphSessionStatus, ResourceCode } from '@shared/models';

import { PermissionsService } from '../../../../services/auth/permissions.service';
import { GraphDto } from '../../models/graph.model';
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
                imports: [CommonModule, HasEntityActionDirective, FlowSessionTypeFilterDropdownComponent],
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

describe('FlowSessionsTableComponent per-session actions', () => {
    /** Renders one running session; `flowActions` are the shown flow's own actions (none: rows of many flows). */
    function renderRunningSession(roleActions: ActionCode[], flowActions?: ActionCode[]): HTMLElement {
        TestBed.configureTestingModule({
            providers: [
                provideRouter([]),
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
                imports: [CommonModule, HasEntityActionDirective, FlowSessionTypeFilterDropdownComponent],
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

    const { Read, Update, Use, Export } = ActionCode;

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
        ['selects to delete with Edit on the flow, though the role has neither', [], [Read, Update], true],
        ['selects to export with Export on the flow', [], [Read, Export], true],
        ["doesn't select when the flow allows neither, though the role allows both", [Update, Export], [Read], false],
        ['asks the role on rows of many flows', [Update], undefined, true],
    ])('%s', (_case, roleActions, flowActions, selectable) => {
        const host = renderRunningSession(roleActions, flowActions);
        expect(host.querySelector('#select-all-checkbox') !== null).toBe(selectable);
        expect(host.querySelector('td.col-select') !== null).toBe(selectable);
    });
});
