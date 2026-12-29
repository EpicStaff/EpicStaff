import { Dialog } from '@angular/cdk/dialog';
import { provideHttpClient } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { CUSTOM_ELEMENTS_SCHEMA } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { MatTooltip } from '@angular/material/tooltip';
import { By } from '@angular/platform-browser';
import { provideRouter, RouterLink } from '@angular/router';
import { StatusBadgeComponent } from '@shared/components';
import { HasEntityActionDirective, TooltipOnOverflowDirective } from '@shared/directives';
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

// The trigger shows through the real status badge, so its label and link render; the header's other children stay stubs.
const TRIGGER_TEST_IMPORTS = [UserDatePipe, RouterLink, MatTooltip, TooltipOnOverflowDirective, StatusBadgeComponent];

/** The TRIGGER item of the session meta row. */
function triggerItem(host: HTMLElement): HTMLElement {
    const item = Array.from(host.querySelectorAll<HTMLElement>('.session-meta-item')).find(
        (candidate) => candidate.querySelector('.session-meta-item__label')?.textContent?.trim() === 'TRIGGER:'
    );
    if (!item) throw new Error('The session meta row has no TRIGGER item');
    return item;
}

// A cut trigger label watches its width for an overflow tooltip; jsdom has no ResizeObserver.
function stubResizeObserver(): void {
    vi.stubGlobal(
        'ResizeObserver',
        class {
            observe(): void {}
            unobserve(): void {}
            disconnect(): void {}
        }
    );
}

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

    beforeEach(stubResizeObserver);
    afterEach(() => {
        vi.restoreAllMocks();
        vi.unstubAllGlobals();
    });

    let fixture: ComponentFixture<RunningGraphHeaderComponent>;

    function renderTrigger(trigger: SessionTrigger): HTMLElement {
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
            set: { imports: TRIGGER_TEST_IMPORTS, schemas: [CUSTOM_ELEMENTS_SCHEMA] },
        });
        fixture = TestBed.createComponent(RunningGraphHeaderComponent);
        fixture.componentRef.setInput('graphId', 3);
        fixture.componentRef.setInput('sessionId', '5');
        fixture.detectChanges();
        return triggerItem(fixture.nativeElement as HTMLElement);
    }

    it('links to the session that started this one, naming its flow and session', () => {
        const link = renderTrigger(dispatched(7, 'Parent flow')).querySelector('a');

        expect(link?.getAttribute('href')).toBe('/graph/7/session/12');
        const label = link?.querySelector('.status-badge__label')?.textContent ?? '';
        expect(label).toContain('Parent flow');
        expect(label).toContain('#12');
    });

    it('shows a cut flow name in a tooltip on the link itself, which a keyboard can reach', async () => {
        vi.spyOn(HTMLElement.prototype, 'scrollWidth', 'get').mockReturnValue(200);
        vi.spyOn(HTMLElement.prototype, 'clientWidth', 'get').mockReturnValue(100);
        renderTrigger(dispatched(7, 'Parent flow'));
        await new Promise<void>((resolve) => requestAnimationFrame(() => resolve()));

        const link = fixture.debugElement.query(By.css('a.trigger-link'));
        const linkTooltip = link.injector.get(MatTooltip, null, { self: true });
        expect(linkTooltip?.message).toContain('Parent flow');
        expect(linkTooltip?.disabled).toBe(false);
        const label = link.query(By.css('.status-badge__label'));
        expect(label.injector.get(MatTooltip, null, { self: true })).toBeNull();
    });

    it.each([
        { name: 'the starting session is not visible', trigger: dispatched(null, null) },
        {
            name: 'an older payload has no starting-session fields',
            trigger: { trigger_type: 'dispatched_by_flow', trigger_id: 12 } as SessionTrigger,
        },
    ])('shows no link when $name', ({ trigger }) => {
        const item = renderTrigger(trigger);

        expect(item.querySelector('a')).toBeNull();
        expect(item.querySelector('.status-badge__label')?.textContent?.trim()).toBe('Dispatched by a flow');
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

    beforeEach(stubResizeObserver);
    afterEach(() => vi.unstubAllGlobals());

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
            set: { imports: TRIGGER_TEST_IMPORTS, schemas: [CUSTOM_ELEMENTS_SCHEMA] },
        });
        const fixture = TestBed.createComponent(RunningGraphHeaderComponent);
        fixture.componentRef.setInput('graphId', 48);
        fixture.componentRef.setInput('sessionId', '241');
        fixture.detectChanges();

        const values = Array.from(
            (fixture.nativeElement as HTMLElement).querySelectorAll('.session-meta-item__value'),
            (el) => el.textContent?.trim()
        );
        const trigger = triggerItem(fixture.nativeElement as HTMLElement).querySelector('.status-badge__label');

        expect(values[0]).toBe('Live');
        expect(values[1]).toBeTruthy();
        expect(trigger?.textContent?.trim()).toBe('Manual Run');
        expect(fixture.componentInstance.previousSessionId).toBe(236);
        expect(fixture.componentInstance.nextSessionId).toBe(240);
    });
});
