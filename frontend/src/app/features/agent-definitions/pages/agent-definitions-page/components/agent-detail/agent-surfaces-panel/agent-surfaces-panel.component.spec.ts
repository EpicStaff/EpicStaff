import { CdkDragDrop, CdkDropList } from '@angular/cdk/drag-drop';
import { provideHttpClient } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { NO_ERRORS_SCHEMA } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { By } from '@angular/platform-browser';

import { PermissionsService } from '../../../../../../../services/auth/permissions.service';
import { ConfigService } from '../../../../../../../services/config';
import { AgentDefaultSurface, AgentSurfacePlace } from '../../../../../models/agent-definition.model';
import { Surface } from '../../../../../models/surface.model';
import { SurfaceCategoryId } from '../../../../../models/surface-category.model';
import { AgentSurfacesPanelComponent } from './agent-surfaces-panel.component';
import { SurfaceCardComponent } from './surface-card/surface-card.component';

/** jsdom has no ResizeObserver; the overflow directives on the category buttons need it to exist. */
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
afterEach(() => vi.unstubAllGlobals());

const SURFACE: Surface = {
    id: 5,
    org: 1,
    name: 'Research',
    instructions: '',
    owner_agent: 1,
    group: null,
    python_tools: [],
    mcp_tools: [],
    storage_items: [],
    knowledge: [],
    created_at: '',
    updated_at: '',
    created_by: null,
    last_edited_by: null,
    last_edited_at: null,
};

function render(
    isRealtimeEnabled: boolean,
    defaultSurfaces: AgentDefaultSurface[] = [],
    readOnly = false
): ComponentFixture<AgentSurfacesPanelComponent> {
    TestBed.configureTestingModule({
        providers: [
            provideHttpClient(),
            provideHttpClientTesting(),
            { provide: ConfigService, useValue: { isRealtimeEnabled } },
            { provide: PermissionsService, useValue: { can: () => true, canAny: () => true } },
        ],
    });
    // The surface cards are not under test here; they render as unknown elements.
    TestBed.overrideComponent(AgentSurfacesPanelComponent, {
        remove: { imports: [SurfaceCardComponent] },
        add: { schemas: [NO_ERRORS_SCHEMA] },
    });
    const fixture = TestBed.createComponent(AgentSurfacesPanelComponent);
    fixture.componentRef.setInput('agentId', 1);
    fixture.componentRef.setInput('surfaces', [SURFACE]);
    fixture.componentRef.setInput('defaultSurfaces', defaultSurfaces);
    fixture.componentRef.setInput('readOnly', readOnly);
    fixture.detectChanges();
    return fixture;
}

/** The drop zone of each category shown, keyed by its category id. */
function dropLists(fixture: ComponentFixture<AgentSurfacesPanelComponent>): Map<SurfaceCategoryId, CdkDropList> {
    const lists = fixture.debugElement
        .queryAll(By.directive(CdkDropList))
        .map((element) => element.injector.get(CdkDropList));
    return new Map(lists.map((list) => [list.data as SurfaceCategoryId, list]));
}

describe('AgentSurfacesPanelComponent', () => {
    it.each([
        { voice: 'off', isRealtimeEnabled: false, categories: ['every-place', 'flow', 'chat'] },
        { voice: 'on', isRealtimeEnabled: true, categories: ['every-place', 'flow', 'chat', 'realtime'] },
    ])('shows the Realtime category only with voice $voice', ({ isRealtimeEnabled, categories }) => {
        const fixture = render(isRealtimeEnabled);

        expect([...dropLists(fixture).keys()]).toEqual(categories);
    });

    it('keeps the hidden Realtime place of a surface dragged from Flow to Chat with voice off', () => {
        const fixture = render(false, [
            { surface: SURFACE.id, place: 'flow' },
            { surface: SURFACE.id, place: 'realtime' },
        ]);
        const sent: AgentSurfacePlace[][] = [];
        fixture.componentInstance.setSurfacePlaces.subscribe(({ places }) => sent.push(places));
        const lists = dropLists(fixture);
        const flow = lists.get('flow')!;
        const chat = lists.get('chat')!;

        chat.dropped.emit({
            previousContainer: flow,
            container: chat,
            item: { data: SURFACE },
        } as unknown as CdkDragDrop<SurfaceCategoryId>);

        expect(sent.map((places) => [...places].sort())).toEqual([['chat', 'realtime']]);
    });

    // The role allows everything: only the agent's own answer, `readOnly`, can hide the buttons.
    it.each([
        { agent: 'may edit', readOnly: false, offered: true },
        { agent: 'may not edit', readOnly: true, offered: false },
    ])('offers Add from shared and Create surface on an agent the user $agent: $offered', ({ readOnly, offered }) => {
        const host = render(false, [], readOnly).nativeElement as HTMLElement;

        expect(host.querySelector('[aria-label="Add from shared"]') !== null).toBe(offered);
        expect(host.querySelector('[aria-label="Create surface"]') !== null).toBe(offered);
    });
});
