import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { DispatchSubflowMessageData, GraphMessage, MessageType } from '../../../../models/graph-session-message.model';
import { SubgraphDispatchMessageComponent } from './subgraph-dispatch-message.component';

const SUBGRAPH_ID = 8;

function dispatchMessage(overrides: Partial<DispatchSubflowMessageData>): GraphMessage {
    return {
        id: 1,
        session: 5,
        name: 'Notify #2 #1742',
        execution_order: 1,
        created_at: '2026-12-01T10:00:00Z',
        uuid: 'message-1',
        metadata: {},
        message_data: {
            message_type: MessageType.SUBGRAPH_DISPATCH,
            state: {},
            input: {},
            subgraph_id: SUBGRAPH_ID,
            started: true,
            child_session_id: 41,
            error: null,
            ...overrides,
        },
    };
}

function render(overrides: Partial<DispatchSubflowMessageData>): HTMLElement {
    const fixture: ComponentFixture<SubgraphDispatchMessageComponent> = TestBed.createComponent(
        SubgraphDispatchMessageComponent
    );
    fixture.componentRef.setInput('message', dispatchMessage(overrides));
    fixture.detectChanges();
    return fixture.nativeElement as HTMLElement;
}

describe('SubgraphDispatchMessageComponent', () => {
    beforeEach(() => TestBed.configureTestingModule({ providers: [provideRouter([])] }));

    it.each([
        { started: true, childSessionId: 41, href: `/graph/${SUBGRAPH_ID}/session/41` },
        { started: false, childSessionId: 42, href: `/graph/${SUBGRAPH_ID}/session/42` },
        { started: false, childSessionId: null, href: null },
        { started: true, childSessionId: undefined, href: null },
    ])(
        'links the child session only when there is one (started $started, child $childSessionId)',
        ({ started, childSessionId, href }) => {
            const element = render({ started, child_session_id: childSessionId });

            expect(element.querySelector('a.session-link')?.getAttribute('href') ?? null).toBe(href);
        }
    );
});
