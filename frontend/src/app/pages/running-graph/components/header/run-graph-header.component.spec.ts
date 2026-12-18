import { Dialog } from '@angular/cdk/dialog';
import { provideHttpClient } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { CUSTOM_ELEMENTS_SCHEMA } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { MatTooltip } from '@angular/material/tooltip';
import { provideRouter, RouterLink } from '@angular/router';
import { HasEntityActionDirective } from '@shared/directives';
import { ActionCode, GraphSessionStatus, ResourceCode } from '@shared/models';
import { UserDatePipe } from '@shared/pipes';
import { EMPTY, of } from 'rxjs';

import { GraphDto } from '../../../../features/flows/models/graph.model';
import {
    GraphSessionLight,
    GraphSessionService,
    SessionTrigger,
} from '../../../../features/flows/services/flows-sessions.service';
import { PermissionsService } from '../../../../services/auth/permissions.service';
import { RunGraphPageService } from '../../services/run-graph-page.service';
import { MemoryService } from '../memory-sidebar/service/memory.service';
import { RunningGraphHeaderComponent } from './run-graph-header.component';

describe('RunningGraphHeaderComponent stop button', () => {
    function render(canRun: boolean, flowActions?: ActionCode[]): HTMLElement {
        TestBed.configureTestingModule({
            providers: [
                provideRouter([]),
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: Dialog, useValue: {} },
                { provide: MemoryService, useValue: {} },
                { provide: RunGraphPageService, useValue: { getMemories: () => [] } },
                {
                    provide: GraphSessionService,
                    useValue: { getSessionsByGraphId: () => of({ results: [] }), getSessionLightById: () => EMPTY },
                },
                {
                    provide: PermissionsService,
                    useValue: {
                        can: (resource: ResourceCode, action: ActionCode) =>
                            canRun && resource === ResourceCode.Flows && action === ActionCode.Use,
                    },
                },
            ],
        });
        TestBed.overrideComponent(RunningGraphHeaderComponent, {
            set: {
                imports: [UserDatePipe, RouterLink, MatTooltip, HasEntityActionDirective],
                schemas: [CUSTOM_ELEMENTS_SCHEMA],
            },
        });
        const fixture = TestBed.createComponent(RunningGraphHeaderComponent);
        fixture.componentRef.setInput('graphId', 3);
        fixture.componentRef.setInput('sessionId', '3');
        fixture.componentRef.setInput('sessionStatus', GraphSessionStatus.RUNNING);
        fixture.componentRef.setInput('graphData', { id: 3, entity_actions_allowed: flowActions } as GraphDto);
        fixture.detectChanges();
        return fixture.nativeElement as HTMLElement;
    }

    it.each([
        ['offers Stop on a running session to a user who can run flows', true, undefined, 1],
        ['hides Stop from a user who cannot run flows', false, undefined, 0],
        ['offers Stop when the flow allows Run though the role does not', false, [ActionCode.Read, ActionCode.Use], 1],
        ['hides Stop when the flow refuses Run though the role allows it', true, [ActionCode.Read], 0],
    ])('%s', (_case, canRun, flowActions, stopButtons) => {
        expect(render(canRun, flowActions).querySelectorAll('app-stop-button')).toHaveLength(stopButtons);
    });
});

describe('RunningGraphHeaderComponent dispatched trigger', () => {
    const dispatched = (graphId: number | null, graphName: string | null): SessionTrigger => ({
        trigger_type: 'dispatched_by_flow',
        trigger_id: 12,
        is_test_run: false,
        triggered_by_session_graph_id: graphId,
        triggered_by_session_graph_name: graphName,
    });

    function renderChip(trigger: SessionTrigger): HTMLElement {
        const dispatchedSession: GraphSessionLight = {
            id: 5,
            graph_id: 3,
            graph_name: 'Orders',
            status: GraphSessionStatus.ENDED,
            status_updated_at: '2026-10-01T10:00:00Z',
            created_at: '2026-10-01T10:00:00Z',
            finished_at: '2026-10-01T10:01:00Z',
            trigger,
        };
        TestBed.configureTestingModule({
            providers: [
                provideRouter([]),
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: Dialog, useValue: {} },
                { provide: MemoryService, useValue: {} },
                { provide: RunGraphPageService, useValue: { getMemories: () => [] } },
                {
                    provide: GraphSessionService,
                    useValue: {
                        getSessionsByGraphId: () => of({ results: [dispatchedSession] }),
                        getSessionLightById: () => of(dispatchedSession),
                        getAdjacentSessionId: () => of(null),
                    },
                },
            ],
        });
        TestBed.overrideComponent(RunningGraphHeaderComponent, {
            set: { imports: [UserDatePipe, RouterLink, MatTooltip], schemas: [CUSTOM_ELEMENTS_SCHEMA] },
        });
        const fixture = TestBed.createComponent(RunningGraphHeaderComponent);
        fixture.componentRef.setInput('graphId', 3);
        fixture.componentRef.setInput('sessionId', '5');
        fixture.detectChanges();
        return (fixture.nativeElement as HTMLElement).querySelector('.trigger-chip') as HTMLElement;
    }

    it('links to the session that started this one', () => {
        const chip = renderChip(dispatched(7, 'Parent flow'));

        expect(chip.querySelector('a')?.getAttribute('href')).toBe('/graph/7/session/12');
    });

    it.each([
        { name: 'the starting session is not visible', trigger: dispatched(null, null) },
        {
            name: 'an older payload has no starting-session fields',
            trigger: { trigger_type: 'dispatched_by_flow', trigger_id: 12 } as SessionTrigger,
        },
    ])('shows no link when $name', ({ trigger }) => {
        expect(renderChip(trigger).querySelector('a')).toBeNull();
    });
});

describe('RunningGraphHeaderComponent session outside the loaded list', () => {
    const session = (id: number, createdAt: string): GraphSessionLight => ({
        id,
        graph_id: 48,
        graph_name: 'Orders',
        status: GraphSessionStatus.ENDED,
        status_updated_at: createdAt,
        created_at: createdAt,
        finished_at: createdAt,
        trigger: { trigger_type: 'manual', trigger_id: null, is_test_run: false },
    });

    it('shows the type, creation time and trigger of the open session', () => {
        const openSession = session(241, '2026-09-02T13:00:39Z');
        TestBed.configureTestingModule({
            providers: [
                provideRouter([]),
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: Dialog, useValue: {} },
                { provide: MemoryService, useValue: {} },
                { provide: RunGraphPageService, useValue: { getMemories: () => [] } },
                {
                    provide: GraphSessionService,
                    useValue: {
                        getSessionsByGraphId: () => of({ results: [session(300, '2026-12-07T20:16:23Z')] }),
                        getSessionLightById: (id: string) => of(id === '241' ? openSession : null),
                        getAdjacentSessionId: (_session: GraphSessionLight, direction: 'older' | 'newer') =>
                            of(direction === 'older' ? 236 : 240),
                    },
                },
            ],
        });
        TestBed.overrideComponent(RunningGraphHeaderComponent, {
            set: { imports: [UserDatePipe, RouterLink, MatTooltip], schemas: [CUSTOM_ELEMENTS_SCHEMA] },
        });
        const fixture = TestBed.createComponent(RunningGraphHeaderComponent);
        fixture.componentRef.setInput('graphId', 48);
        fixture.componentRef.setInput('sessionId', '241');
        fixture.detectChanges();

        const values = Array.from(
            (fixture.nativeElement as HTMLElement).querySelectorAll('.session-meta-item__value'),
            (el) => el.textContent?.trim()
        );
        const chip = (fixture.nativeElement as HTMLElement).querySelector('.trigger-chip');

        expect(values[0]).toBe('Live');
        expect(values[1]).toBeTruthy();
        expect(chip?.textContent?.trim()).toBe('Manual Run');
        expect(fixture.componentInstance.previousSessionId).toBe(236);
        expect(fixture.componentInstance.nextSessionId).toBe(240);
    });
});
