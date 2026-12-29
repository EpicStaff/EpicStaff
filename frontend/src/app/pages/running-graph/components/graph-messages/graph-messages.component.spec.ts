import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { GraphSessionStatus } from '@shared/models';
import { of } from 'rxjs';

import { SseTicketService } from '../../../../services/auth/sse-ticket.service';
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

    it('shows the approval request and the decision with the message, the decider and the comment', () => {
        const element = render(
            [
                message('Refund approval #2 #70', {
                    message_type: 'approval_requested',
                    message: 'Approve the refund of 40 EUR?',
                } as unknown as MessageData),
                message('Refund approval #2 #70', {
                    message_type: 'approval_decided',
                    decision: 'approved',
                    decided_by_display: 'Mia Member',
                    comment: 'Looks fine',
                } as unknown as MessageData),
            ],
            null
        );

        const timeline = element.textContent ?? '';
        expect(timeline).toContain('Approve the refund of 40 EUR?');
        expect(timeline).toContain('Mia Member');
        expect(timeline).toContain('Looks fine');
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

/** Records every live stream the view opens; the server side of a stream is not what these tests read. */
class RecordingEventSource {
    static opened: string[] = [];
    onopen: (() => void) | null = null;
    onmessage: (() => void) | null = null;
    onerror: (() => void) | null = null;

    constructor(url: string) {
        RecordingEventSource.opened.push(url);
    }

    addEventListener(): void {}
    close(): void {}
}

describe('GraphMessagesComponent while the session waits for approval', () => {
    const POLL_MS = 5000;
    let httpMock: HttpTestingController;

    const isSessionRead = (request: { url: string }) => request.url === `/api/sessions/${SESSION_ID}/`;
    const isMessagesRead = (request: { url: string }) => request.url === '/api/graph-session-messages/';

    /** Answers every pending read of the session's messages; returns how many there were. */
    function serveMessageReads(): number {
        const reads = httpMock.match(isMessagesRead);
        reads.forEach((read) => read.flush(page([])));
        return reads.length;
    }

    beforeEach(() => {
        vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'setInterval', 'clearInterval'] });
        RecordingEventSource.opened = [];
        vi.stubGlobal('EventSource', RecordingEventSource);
        TestBed.configureTestingModule({
            imports: [GraphMessagesComponent],
            providers: [
                provideRouter([]),
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: '/api/' } as unknown as ConfigService },
                { provide: SseTicketService, useValue: { fetchTicket: () => of('ticket') } },
            ],
        });
        httpMock = TestBed.inject(HttpTestingController);
    });

    afterEach(() => {
        vi.useRealTimers();
        vi.unstubAllGlobals();
    });

    it('polls the session every 5 s and, once it runs again, reloads the messages and reopens the stream', () => {
        const fixture = TestBed.createComponent(GraphMessagesComponent);
        fixture.componentRef.setInput('graphId', GRAPH_ID);
        fixture.componentRef.setInput('sessionId', SESSION_ID);
        fixture.detectChanges();
        httpMock
            .expectOne(isSessionRead)
            .flush({ id: Number(SESSION_ID), status: GraphSessionStatus.WAITING_FOR_USER });
        httpMock.expectOne((request) => request.url === `/api/sessions/${SESSION_ID}/warnings/`).flush(null);
        httpMock.expectOne((request) => request.url === `/api/graphs/${GRAPH_ID}/`).flush(rootGraph());
        httpMock.expectOne((request) => request.url === '/api/graph-light/').flush(page(VISIBLE_FLOWS));
        fixture.detectChanges();
        serveMessageReads();
        const streamsBeforeTheRun = RecordingEventSource.opened.length;

        vi.advanceTimersByTime(POLL_MS - 1);
        expect(httpMock.match(isSessionRead)).toHaveLength(0);
        vi.advanceTimersByTime(1);
        httpMock.expectOne(isSessionRead).flush({ id: Number(SESSION_ID), status: GraphSessionStatus.RUNNING });
        fixture.detectChanges();

        expect(serveMessageReads()).toBeGreaterThan(0);
        expect(RecordingEventSource.opened.length).toBeGreaterThan(streamsBeforeTheRun);

        vi.advanceTimersByTime(POLL_MS * 3);
        expect(httpMock.match(isSessionRead)).toHaveLength(0);
    });

    function approvalRequested(text: string): GraphMessage {
        return message('Refund approval #2 #70', {
            message_type: 'approval_requested',
            message: text,
        } as unknown as MessageData);
    }

    /** Opens the view on a session that waits on the request in `sessionMessages`. */
    function openWaitingSession(sessionMessages: GraphMessage[]): ComponentFixture<GraphMessagesComponent> {
        const fixture = TestBed.createComponent(GraphMessagesComponent);
        fixture.componentRef.setInput('graphId', GRAPH_ID);
        fixture.componentRef.setInput('sessionId', SESSION_ID);
        fixture.detectChanges();
        httpMock
            .expectOne(isSessionRead)
            .flush({ id: Number(SESSION_ID), status: GraphSessionStatus.WAITING_FOR_USER });
        httpMock.expectOne((request) => request.url === `/api/sessions/${SESSION_ID}/warnings/`).flush(null);
        httpMock.expectOne((request) => request.url === `/api/graphs/${GRAPH_ID}/`).flush(rootGraph());
        httpMock.expectOne((request) => request.url === '/api/graph-light/').flush(page(VISIBLE_FLOWS));
        fixture.detectChanges();
        httpMock.match(isMessagesRead).forEach((read) => read.flush(page(sessionMessages)));
        fixture.detectChanges();
        return fixture;
    }

    const banner = (fixture: ComponentFixture<GraphMessagesComponent>): HTMLElement | null =>
        (fixture.nativeElement as HTMLElement).querySelector('.waiting-banner');

    it('shows the newest request when the session paused again between two polls', () => {
        const firstRequest = approvalRequested('Approve the refund of 40 EUR?');
        const fixture = openWaitingSession([firstRequest]);
        expect(banner(fixture)?.textContent).toContain('Approve the refund of 40 EUR?');

        // Meanwhile a decision resumed the run, which reached a second Human node.
        const decided = message('Refund approval #2 #70', {
            message_type: 'approval_decided',
            decision: 'approved',
            decided_by_display: 'Mia Member',
            comment: null,
        } as unknown as MessageData);
        const secondRequest = approvalRequested('Send the refund to the bank?');
        vi.advanceTimersByTime(POLL_MS);
        httpMock
            .expectOne(isSessionRead)
            .flush({ id: Number(SESSION_ID), status: GraphSessionStatus.WAITING_FOR_USER });
        for (const read of httpMock.match(isMessagesRead)) {
            read.flush({ count: 3, next: null, previous: null, results: [secondRequest] });
        }
        httpMock.match(isMessagesRead).forEach((read) => read.flush(page([firstRequest, decided, secondRequest])));
        fixture.detectChanges();

        expect(banner(fixture)?.textContent).toContain('Send the refund to the bank?');
        expect(banner(fixture)?.textContent).not.toContain('Approve the refund of 40 EUR?');
    });

    it('hides the waiting banner and stops polling once the host stopped the session', () => {
        const fixture = openWaitingSession([approvalRequested('Approve the refund of 40 EUR?')]);
        expect(banner(fixture)).not.toBeNull();

        fixture.componentInstance.markStopped();
        fixture.detectChanges();

        expect(banner(fixture)).toBeNull();
        vi.advanceTimersByTime(POLL_MS * 2);
        expect(httpMock.match(isSessionRead)).toHaveLength(0);
    });
});
