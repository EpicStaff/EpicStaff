import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { GraphSessionStatus } from '@shared/models';

import { ConfigService } from '../../../../services/config';
import { GraphMessage, MessageData, MessageType } from '../../models/graph-session-message.model';
import { GraphMessagesComponent } from './graph-messages.component';

const GRAPH_ID = 3;
const BILLING_FLOW_ID = 8;
const ARCHIVE_FLOW_ID = 9;
const SESSION_ID = '5';

const HIDDEN_FLOW_ID = 10;

const VISIBLE_FLOWS = [
    { id: GRAPH_ID, name: 'Orders' },
    { id: BILLING_FLOW_ID, name: 'Billing' },
];

let nextMessageId = 1;

function message(name: string, data: MessageData): GraphMessage {
    const id = nextMessageId++;
    return {
        id,
        session: Number(SESSION_ID),
        name,
        execution_order: id,
        created_at: `2026-10-21T10:00:${String(id).padStart(2, '0')}Z`,
        uuid: `message-${id}`,
        metadata: {},
        message_data: data,
    };
}

function startMessage(name: string): GraphMessage {
    return message(name, { message_type: MessageType.START, input: {} });
}

function finishMessage(name: string): GraphMessage {
    return message(name, { message_type: MessageType.FINISH, output: {}, state: {} });
}

function subgraphStartMessage(name: string, subgraphId: number): GraphMessage {
    return message(name, {
        message_type: MessageType.SUBGRAPH_START,
        input: {},
        state: { variables: {}, state_history: [] },
        subgraph_id: subgraphId,
        messages_count_by_subgraph: {},
    });
}

function subgraphFinishMessage(name: string): GraphMessage {
    return message(name, {
        message_type: MessageType.SUBGRAPH_FINISH,
        output: {},
        state: { variables: {}, state_history: [] },
    });
}

function subgraphDispatchMessage(name: string, subgraphId: number, childSessionId: number): GraphMessage {
    return message(name, {
        message_type: MessageType.SUBGRAPH_DISPATCH,
        state: {},
        input: {},
        subgraph_id: subgraphId,
        started: true,
        child_session_id: childSessionId,
        error: null,
    });
}

function rootGraph() {
    return { id: GRAPH_ID, name: 'Orders', subgraph_node_list: [] };
}

function page<T>(results: T[]) {
    return { count: results.length, next: null, previous: null, results };
}

/**
 * Plays the backend for one ended session. Every endpoint must be called exactly as often as
 * stated here: `expectOne` fails on a missing or repeated call, and `verify()` in afterEach fails
 * on any request nobody answered.
 */
function serveEndedSession(
    fixture: ComponentFixture<GraphMessagesComponent>,
    httpMock: HttpTestingController,
    sessionMessages: GraphMessage[],
    warnings: object | null
): void {
    httpMock
        .expectOne((request) => request.url === `/api/sessions/${SESSION_ID}/`)
        .flush({ id: Number(SESSION_ID), status: GraphSessionStatus.ENDED });
    httpMock.expectOne((request) => request.url === `/api/sessions/${SESSION_ID}/warnings/`).flush(warnings);
    httpMock.expectOne((request) => request.url === `/api/graphs/${GRAPH_ID}/`).flush(rootGraph());
    httpMock.expectOne((request) => request.url === '/api/graph-light/').flush(page(VISIBLE_FLOWS));
    fixture.detectChanges();

    // An ended session reads its messages twice: the first page, and one reconcile pass that
    // backfills anything the live stream missed.
    const messageReads = httpMock.match((request) => request.url === '/api/graph-session-messages/');
    expect(messageReads).toHaveLength(2);
    messageReads.forEach((read) => read.flush(page(sessionMessages)));
    fixture.detectChanges();
}

function texts(element: HTMLElement, selector: string): string[] {
    return Array.from(element.querySelectorAll(selector)).map((node) => node.textContent?.trim() ?? '');
}

describe('GraphMessagesComponent', () => {
    let httpMock: HttpTestingController;
    let currentFixture: ComponentFixture<GraphMessagesComponent>;

    function render(sessionMessages: GraphMessage[], warnings: object | null): HTMLElement {
        const fixture = TestBed.createComponent(GraphMessagesComponent);
        currentFixture = fixture;
        fixture.componentRef.setInput('graphId', GRAPH_ID);
        fixture.componentRef.setInput('sessionId', SESSION_ID);
        fixture.detectChanges();
        serveEndedSession(fixture, httpMock, sessionMessages, warnings);
        return fixture.nativeElement as HTMLElement;
    }

    beforeEach(() => {
        TestBed.configureTestingModule({
            imports: [GraphMessagesComponent],
            providers: [
                provideRouter([]),
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: '/api/' } as unknown as ConfigService },
            ],
        });
        httpMock = TestBed.inject(HttpTestingController);
    });

    afterEach(() => httpMock.verify());

    it('links a dispatched subflow card to the child session of the dispatched flow', () => {
        const element = render([subgraphDispatchMessage('Notify #4 #61', BILLING_FLOW_ID, 41)], null);

        const link = element.querySelector('app-subgraph-dispatch-message a.session-link');
        expect(link?.getAttribute('href')).toBe(`/graph/${BILLING_FLOW_ID}/session/41`);
    });

    it('shows the child session of a subflow the user cannot see as plain text with a lock, not a link', () => {
        const element = render([subgraphDispatchMessage('Notify #4 #61', HIDDEN_FLOW_ID, 42)], null);

        const card = element.querySelector('app-subgraph-dispatch-message');
        expect(card?.querySelector('a.session-link')).toBeNull();
        expect(card?.textContent).toContain('session #42');
        expect(card?.querySelector('app-hidden-item-lock')).not.toBeNull();
    });

    it('groups a dispatched subflow under the inline subflow that ran the node, not at the top level', () => {
        const element = render(
            [
                subgraphStartMessage('Sub #2 #55', ARCHIVE_FLOW_ID),
                subgraphDispatchMessage('Notify #4 #61', BILLING_FLOW_ID, 41),
                subgraphFinishMessage('Sub #2 #55'),
            ],
            null
        );

        expect(element.querySelector('app-subgraph-dispatch-message')).toBeNull();

        element.querySelector<HTMLButtonElement>('app-view-nested-messages-button button')?.click();
        currentFixture.detectChanges();

        expect(element.querySelectorAll('.subgraph-drilldown__messages app-subgraph-dispatch-message')).toHaveLength(1);
    });

    it('shows a node by its label without the appended node id, and the reason of an object warning', () => {
        const element = render([startMessage('Fetch #3 #1742'), finishMessage('Fetch #3 #1742')], {
            messages: [
                'Persistent variable "x" was not found.',
                {
                    type: 'knowledge_collection_without_search_config',
                    node_id: 12,
                    node_name: 'Researcher',
                    node_type: 'agent',
                    collection_id: 4,
                    collection_name: 'Handbook',
                    reason: "Knowledge collection 'Handbook' has no search configuration.",
                },
            ],
        });

        expect(texts(element, 'app-start-message .node-name')).toEqual(['Fetch #3']);
        expect(texts(element, 'app-finish-message .node-name')).toEqual(['Fetch #3']);
        expect(texts(element, 'app-warning-messages .warning-text')).toEqual([
            'Persistent variable "x" was not found.',
            "Knowledge collection 'Handbook' has no search configuration.",
        ]);
    });

    it.each([
        { stored: 'a null body', warnings: null },
        { stored: 'the empty-object column default', warnings: { messages: {} } },
    ])('still shows the run log, with no warnings block, when the endpoint answers with $stored', ({ warnings }) => {
        const element = render([startMessage('Fetch #3 #1742')], warnings);

        expect(texts(element, 'app-start-message .node-name')).toEqual(['Fetch #3']);
        expect(element.querySelector('app-warning-messages .warning-container')).toBeNull();
    });
});
