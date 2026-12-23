import { HttpRequest, provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { of } from 'rxjs';

import { ActiveOrgService } from '../../services/auth/active-org.service';
import { SseTicketService } from '../../services/auth/sse-ticket.service';
import { ConfigService } from '../../services/config';
import { ToastService } from '../../services/notifications';
import { ApprovalsPageComponent } from './approvals-page.component';

const OPEN_ROW = {
    id: 31,
    status: 'pending',
    message: 'Approve the refund of 40 EUR?',
    flow: { id: 4, name: 'Refunds' },
    node_name: 'Refund approval',
    session_id: 12,
    created_at: '2026-12-10T09:00:00Z',
    expires_at: null as string | null,
    decided_at: null,
    decided_by_display: null,
    decision_comment: null,
    can_open_session: true,
    response_type: 'boolean',
    choices: [],
    allow_multiple_choices: false,
    answer: null,
};
const OPTIONS = ['Refund in full', 'Partial refund', 'Store credit'];
const ONE_ANSWER_ROW = { ...OPEN_ROW, response_type: 'choices', choices: OPTIONS };
const SEVERAL_ANSWERS_ROW = { ...ONE_ANSWER_ROW, allow_multiple_choices: true };
const ONE_ANSWER_OR_OTHER_ROW = { ...ONE_ANSWER_ROW, allow_other_answer: true };
const SEVERAL_ANSWERS_OR_OTHER_ROW = { ...SEVERAL_ANSWERS_ROW, allow_other_answer: true };
const OTHER_TEXT = 'Refund by bank transfer';
const TEXT_ROW = { ...OPEN_ROW, response_type: 'text' };
const DECIDED_BY_ANOTHER = {
    ...OPEN_ROW,
    status: 'approved',
    decided_at: '2026-12-10T09:05:00Z',
    decided_by_display: 'Zoe Admin',
};
const DEFAULT_PAGE_SIZE = 20;
const ACTIVE_ORG_ID = 7;
/** Longer than any debounce or reconnect backoff the live updates may wait. */
const LONG_WAIT_MS = 60_000;

/** EventSource double: records every stream the page opens and lets a test fire its events. */
class FakeEventSource {
    static instances: FakeEventSource[] = [];
    readonly listeners = new Map<string, ((event: MessageEvent) => void)[]>();
    onopen: (() => void) | null = null;
    onerror: ((event: Event) => void) | null = null;
    onmessage: ((event: MessageEvent) => void) | null = null;
    closed = false;

    constructor(readonly url: string) {
        FakeEventSource.instances.push(this);
    }

    static latest(): FakeEventSource {
        const latest = FakeEventSource.instances.at(-1);
        expect(latest, 'an open approvals stream').toBeDefined();
        return latest!;
    }

    addEventListener(type: string, listener: (event: MessageEvent) => void): void {
        this.listeners.set(type, [...(this.listeners.get(type) ?? []), listener]);
    }

    removeEventListener(type: string, listener: (event: MessageEvent) => void): void {
        this.listeners.set(
            type,
            (this.listeners.get(type) ?? []).filter((registered) => registered !== listener)
        );
    }

    close(): void {
        this.closed = true;
    }

    emit(type: string, data: unknown): void {
        const event = new MessageEvent(type, { data: JSON.stringify(data) });
        for (const listener of this.listeners.get(type) ?? []) listener(event);
    }

    /** The connection dropped, as the browser reports it. */
    fail(): void {
        const event = new Event('error');
        this.onerror?.(event);
        for (const listener of this.listeners.get('error') ?? []) listener(event as MessageEvent);
    }
}

type ListRow = { flow: { id: number } } & Record<string, unknown>;

/** A list page as the API sends it; the counts default to what `results` alone would give. */
function page(
    results: ListRow[],
    extra: { count?: number; tab_counts?: object; flow_counts?: Record<string, number> } = {}
) {
    const flowCounts: Record<string, number> = {};
    for (const row of results) flowCounts[String(row.flow.id)] = (flowCounts[String(row.flow.id)] ?? 0) + 1;
    return {
        count: results.length,
        next: null,
        previous: null,
        results,
        tab_counts: { pending: results.length, decided: 0 },
        flow_counts: flowCounts,
        ...extra,
    };
}

const isListRead = (request: HttpRequest<unknown>) =>
    request.method === 'GET' && request.urlWithParams.includes('/api/approval-requests/');
const isDecide = (request: HttpRequest<unknown>) =>
    request.method === 'POST' && request.url === `/api/approval-requests/${OPEN_ROW.id}/decide/`;

function paramsOf(request: HttpRequest<unknown>): Record<string, string | null> {
    return Object.fromEntries(request.params.keys().map((key) => [key, request.params.get(key)]));
}

describe('ApprovalsPageComponent', () => {
    let httpMock: HttpTestingController;
    let toast: Record<'success' | 'error' | 'warning' | 'info' | 'show', ReturnType<typeof vi.fn>>;
    let fixture: ComponentFixture<ApprovalsPageComponent>;

    /** Answers every waiting list read: the Waiting tab gets `open`, the Closed tab `decided`. */
    function serveLists(open: ListRow[], decided: ListRow[]): void {
        for (const read of httpMock.match(isListRead)) {
            read.flush(page(read.request.params.get('status') === 'decided' ? decided : open));
        }
        fixture.detectChanges();
    }

    function element(): HTMLElement {
        return fixture.nativeElement as HTMLElement;
    }

    function byTestId(testId: string): HTMLElement {
        const found = element().querySelector<HTMLElement>(`[data-testid="${testId}"]`);
        expect(found, testId).not.toBeNull();
        return found!;
    }

    function button(label: string): HTMLElement | undefined {
        return Array.from(element().querySelectorAll<HTMLElement>('button')).find(
            (candidate) => candidate.textContent?.trim() === label
        );
    }

    /** The tab whose label starts with `label`; its text also carries its count. */
    function tab(label: 'Waiting' | 'Closed'): HTMLElement {
        const found = Array.from(element().querySelectorAll<HTMLElement>('.tab-btn')).find((candidate) =>
            candidate.textContent?.trim().startsWith(label)
        );
        expect(found, `${label} tab`).toBeDefined();
        return found!;
    }

    function tabCount(label: 'Waiting' | 'Closed'): number {
        return Number(tab(label).textContent!.replace(/\D/g, ''));
    }

    function click(target: HTMLElement): void {
        target.click();
        fixture.detectChanges();
    }

    function writeComment(text: string): void {
        const field = element().querySelector<HTMLTextAreaElement>('textarea')!;
        field.value = text;
        field.dispatchEvent(new Event('input'));
        fixture.detectChanges();
    }

    /** Reloads the Waiting tab so it shows `rows`. */
    function showOpenRows(rows: ListRow[]): void {
        click(tab('Closed'));
        serveLists([], []);
        click(tab('Waiting'));
        serveLists(rows, []);
    }

    function showOpen(row: ListRow): void {
        showOpenRows([row]);
    }

    /** Clicks the option shown as `option`, through its label when it has one. */
    function choose(option: string): void {
        const shown = Array.from(element().querySelectorAll<HTMLElement>('*')).find(
            (candidate) =>
                candidate.textContent?.trim() === option &&
                !Array.from(candidate.children).some((child) => child.textContent?.trim() === option)
        );
        expect(shown, `option ${option}`).toBeDefined();
        click(shown!.closest('label') ?? shown!);
    }

    function typeAnswer(text: string): void {
        writeComment(text);
    }

    /** Picks the "Other" choice of a Choices request, through its label when it has one. */
    function chooseOther(): void {
        const other = byTestId('approval-other-option');
        click(other.closest('label') ?? other);
    }

    /** Types the approver's own answer into the "Other" field. */
    function typeOther(text: string): void {
        const host = byTestId('approval-other-input');
        const field =
            host instanceof HTMLInputElement || host instanceof HTMLTextAreaElement
                ? host
                : host.querySelector<HTMLInputElement | HTMLTextAreaElement>('input, textarea');
        expect(field, 'Other answer field').not.toBeNull();
        field!.value = text;
        field!.dispatchEvent(new Event('input'));
        fixture.detectChanges();
    }

    function submit(): void {
        const shown = button('Submit answer');
        expect(shown, 'Submit answer button').toBeDefined();
        click(shown!);
    }

    function toastTexts(): string {
        return JSON.stringify(Object.values(toast).flatMap((method) => method.mock.calls));
    }

    afterEach(() => {
        vi.useRealTimers();
        vi.unstubAllGlobals();
    });

    beforeEach(() => {
        // jsdom has no ResizeObserver; the shared button's collapse-on-overflow needs one.
        vi.stubGlobal(
            'ResizeObserver',
            class {
                observe(): void {}
                unobserve(): void {}
                disconnect(): void {}
            }
        );
        FakeEventSource.instances = [];
        vi.stubGlobal('EventSource', FakeEventSource);
        let ticketsIssued = 0;
        const fetchTicket = vi.fn(() => of(`ticket-${++ticketsIssued}`));
        toast = { success: vi.fn(), error: vi.fn(), warning: vi.fn(), info: vi.fn(), show: vi.fn() };
        TestBed.configureTestingModule({
            imports: [ApprovalsPageComponent],
            providers: [
                provideRouter([]),
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: '/api/' } as unknown as ConfigService },
                { provide: ToastService, useValue: toast },
                { provide: SseTicketService, useValue: { fetchTicket } as unknown as SseTicketService },
            ],
        });
        TestBed.inject(ActiveOrgService).set(ACTIVE_ORG_ID);
        httpMock = TestBed.inject(HttpTestingController);
        fixture = TestBed.createComponent(ApprovalsPageComponent);
        fixture.detectChanges();
        serveLists([OPEN_ROW], []);
    });

    it('sends the decision with the comment written on the row', () => {
        writeComment('Looks fine');

        click(button('Approve')!);

        const decide = httpMock.expectOne(isDecide);
        expect(decide.request.body).toEqual({ decision: 'approved', comment: 'Looks fine' });
    });

    it.each([
        {
            form: 'Choices with one answer',
            row: ONE_ANSWER_ROW,
            answerIt: () => choose('Partial refund'),
            body: { answer: 'Partial refund' },
        },
        {
            form: 'Choices with several answers',
            row: SEVERAL_ANSWERS_ROW,
            answerIt: () => {
                choose('Refund in full');
                choose('Store credit');
            },
            body: { answer: ['Refund in full', 'Store credit'] },
        },
        {
            form: 'Text',
            row: TEXT_ROW,
            answerIt: () => typeAnswer('Refund the shipping only'),
            body: { answer: 'Refund the shipping only' },
        },
    ])('sends the answer of a $form request, and nothing before there is one', ({ row, answerIt, body }) => {
        showOpen(row);

        submit();
        httpMock.expectNone(isDecide);

        answerIt();
        submit();

        const decide = httpMock.expectOne(isDecide);
        expect(decide.request.body).toEqual(body);
    });

    // "Other" is never sent with listed options: picking one clears the other.
    it.each([
        {
            steps: 'one answer: a listed option, then Other',
            row: ONE_ANSWER_OR_OTHER_ROW,
            answerIt: () => {
                choose('Partial refund');
                chooseOther();
                typeOther(OTHER_TEXT);
            },
            body: { other_answer: OTHER_TEXT },
        },
        {
            steps: 'several answers: two listed options, then Other',
            row: SEVERAL_ANSWERS_OR_OTHER_ROW,
            answerIt: () => {
                choose('Refund in full');
                choose('Store credit');
                chooseOther();
                typeOther(OTHER_TEXT);
            },
            body: { other_answer: OTHER_TEXT },
        },
        {
            steps: 'one answer: Other, then a listed option',
            row: ONE_ANSWER_OR_OTHER_ROW,
            answerIt: () => {
                chooseOther();
                typeOther(OTHER_TEXT);
                choose('Partial refund');
            },
            body: { answer: 'Partial refund' },
        },
        {
            steps: 'several answers: a listed option, Other, then another listed option',
            row: SEVERAL_ANSWERS_OR_OTHER_ROW,
            answerIt: () => {
                choose('Refund in full');
                chooseOther();
                typeOther(OTHER_TEXT);
                choose('Store credit');
            },
            body: { answer: ['Store credit'] },
        },
    ])('sends only the last kind of answer picked, $steps', ({ row, answerIt, body }) => {
        showOpen(row);

        answerIt();
        submit();

        const decide = httpMock.expectOne(isDecide);
        expect(decide.request.body).toEqual(body);
    });

    it.each([
        { refused: 'other_answer', atOtherField: true },
        { refused: 'answer', atOtherField: false },
    ])(
        'shows a refused $refused at the Other field: $atOtherField, else in a toast, and keeps the row open',
        ({ refused, atOtherField }) => {
            const reason = 'Server reason 4b1e';
            showOpen(ONE_ANSWER_OR_OTHER_ROW);
            chooseOther();
            typeOther(OTHER_TEXT);
            submit();

            httpMock.expectOne(isDecide).flush(
                {
                    type: 'validation_error',
                    errors: [{ code: 'invalid', detail: reason, attr: refused, context: null }],
                },
                { status: 400, statusText: 'Bad Request' }
            );
            fixture.detectChanges();

            expect(byTestId('approval-other-input').textContent?.includes(reason)).toBe(atOtherField);
            expect(toastTexts().includes(reason)).toBe(!atOtherField);
            expect(button('Submit answer')).toBeDefined();
            httpMock.expectNone(isListRead);
        }
    );

    // A check mark tells the approver they may pick more than one option; one answer shows none.
    it.each([
        ['one answer', 0, ONE_ANSWER_ROW],
        ['several answers', OPTIONS.length, SEVERAL_ANSWERS_ROW],
    ])('shows check marks on the options of a Choices request with %s: %i', (_case, marks, row) => {
        showOpen(row);

        expect(element().querySelectorAll('.option-chip__mark')).toHaveLength(marks);
    });

    it('sends no Text answer over 5000 characters, and sends one of 5000', () => {
        showOpen(TEXT_ROW);

        typeAnswer('x'.repeat(5001));
        submit();
        httpMock.expectNone(isDecide);

        typeAnswer('x'.repeat(5000));
        submit();
        const decide = httpMock.expectOne(isDecide);
        expect(decide.request.body).toEqual({ answer: 'x'.repeat(5000) });
    });

    it.each([
        { allowed: true, shown: true },
        { allowed: false, shown: false },
    ])('offers to open the session and the flow only with FLOWS:READ: $allowed', ({ allowed, shown }) => {
        showOpen({ ...OPEN_ROW, can_open_session: allowed });

        expect(button('Open session') !== undefined).toBe(shown);
        expect(button('Open flow') !== undefined).toBe(shown);
    });

    it('shows who decided first when the request is already decided, and moves the row to Closed', () => {
        click(button('Approve')!);

        httpMock.expectOne(isDecide).flush(
            {
                type: 'client_error',
                errors: [
                    {
                        code: 'already_decided',
                        detail: 'This request is already decided.',
                        attr: null,
                        context: { status: 'approved', decided_by_display: 'Zoe Admin' },
                    },
                ],
            },
            { status: 409, statusText: 'Conflict' }
        );
        fixture.detectChanges();
        serveLists([], [DECIDED_BY_ANOTHER]);

        expect(toastTexts()).toContain('Zoe Admin');
        expect(button('Approve')).toBeUndefined();

        click(tab('Closed'));
        serveLists([], [DECIDED_BY_ANOTHER]);

        expect(element().textContent).toContain(OPEN_ROW.message);
        expect(element().textContent).toContain('Zoe Admin');
    });

    it('says the request timed out when the deadline beat the decision, not who decided it', () => {
        click(button('Approve')!);

        httpMock.expectOne(isDecide).flush(
            {
                type: 'client_error',
                errors: [
                    {
                        code: 'already_decided',
                        detail: 'This request is already decided.',
                        attr: null,
                        context: { status: 'timed_out', decided_by_display: 'Timeout' },
                    },
                ],
            },
            { status: 409, statusText: 'Conflict' }
        );
        fixture.detectChanges();
        serveLists([], [{ ...OPEN_ROW, status: 'timed_out', decided_by_display: 'Timeout' }]);

        expect(toastTexts().toLowerCase()).toContain('timed out');
        expect(toastTexts()).not.toContain('decided by');
        expect(button('Approve')).toBeUndefined();
    });

    it('shows each row under its flow, flows in the order their first row comes, with the flow total on all pages', () => {
        const refunds = { id: 4, name: 'Refunds' };
        const onboarding = { id: 5, name: 'Onboarding' };
        const row = (id: number, flow: { id: number; name: string }) => ({
            ...OPEN_ROW,
            id,
            flow,
            message: `Request ${id}`,
        });
        click(tab('Closed'));
        serveLists([], []);
        click(tab('Waiting'));
        httpMock.expectOne(isListRead).flush(
            page([row(1, onboarding), row(2, refunds), row(3, onboarding), row(4, refunds)], {
                count: 40,
                flow_counts: { '5': 7, '4': 33 },
            })
        );
        fixture.detectChanges();

        const groups = Array.from(element().querySelectorAll<HTMLElement>('section')).map((section) => [
            section.querySelector('h2')!.textContent!.trim(),
            parseInt(section.querySelector('.flow-group__count')!.textContent!, 10),
            Array.from(section.querySelectorAll('li')).map((entry) => entry.querySelector('p')!.textContent!.trim()),
        ]);
        expect(groups).toEqual([
            ['Onboarding', 7, ['Request 1', 'Request 3']],
            ['Refunds', 33, ['Request 2', 'Request 4']],
        ]);
    });

    it('takes a decided request out of the Waiting count and its flow total, and adds it to Closed', () => {
        click(tab('Closed'));
        serveLists([], []);
        click(tab('Waiting'));
        httpMock.expectOne(isListRead).flush(
            page([OPEN_ROW, { ...OPEN_ROW, id: 32 }], {
                count: 9,
                tab_counts: { pending: 9, decided: 4 },
                flow_counts: { '4': 9 },
            })
        );
        fixture.detectChanges();

        click(button('Approve')!);
        httpMock.expectOne(isDecide).flush({ ...OPEN_ROW, status: 'approved' });
        fixture.detectChanges();

        expect(tabCount('Waiting')).toBe(8);
        expect(tabCount('Closed')).toBe(5);
        expect(parseInt(element().querySelector('.flow-group__count')!.textContent!, 10)).toBe(8);
        httpMock.expectNone(isListRead);
    });

    it.each([
        { case: 'a deadline', expiresIn: (2 * 24 + 4) * 3_600_000 + 1_800_000, shown: '2d 4h' },
        { case: 'no deadline', expiresIn: null, shown: null },
    ])('shows the time left on a request with $case', ({ expiresIn, shown }) => {
        const expiresAt = expiresIn === null ? null : new Date(Date.now() + expiresIn).toISOString();
        showOpen({ ...OPEN_ROW, expires_at: expiresAt });

        const badge = element().querySelector('[data-testid="approval-time-left"]');
        expect(badge?.textContent?.trim() ?? null).toBe(shown);
    });

    describe('list reads', () => {
        const PENDING_DEFAULTS = { status: 'pending', order: 'oldest', limit: '20', offset: '0' };
        const CLOSED_DEFAULTS = { status: 'decided', order: 'newest', limit: '20', offset: '0' };

        /** Answers the waiting read with a full page out of three, then opens page 2. */
        function toPageTwo(): void {
            const read = httpMock.expectOne(isListRead);
            const rows = Array.from({ length: DEFAULT_PAGE_SIZE }, (_, index) => ({ ...OPEN_ROW, id: 100 + index }));
            read.flush(page(rows, { count: 3 * DEFAULT_PAGE_SIZE }));
            fixture.detectChanges();
            click(byTestId('approvals-pagination').querySelector<HTMLElement>('[aria-label="Page 2"]')!);
            expect(paramsOf(httpMock.expectOne(isListRead).request)['offset']).toBe('20');
        }

        function typeSearch(text: string): void {
            const field = byTestId('approvals-search').querySelector<HTMLInputElement>('input')!;
            field.value = text;
            field.dispatchEvent(new Event('input'));
            fixture.detectChanges();
            vi.advanceTimersByTime(300);
            fixture.detectChanges();
        }

        function pick(testId: string, option: string): void {
            click(byTestId(testId).querySelector<HTMLElement>('[data-test="select-trigger"]')!);
            const shown = Array.from(document.querySelectorAll<HTMLElement>('[data-test="select-option"]')).find(
                (candidate) => candidate.textContent?.trim() === option
            );
            expect(shown, `${option} option`).toBeDefined();
            click(shown!);
        }

        function stepRowsPerPageUp(): void {
            click(byTestId('approvals-rows-per-page').querySelector<HTMLElement>('button[aria-label="Increase"]')!);
            vi.advanceTimersByTime(300);
            fixture.detectChanges();
        }

        /** Page 2 of the Waiting tab, its read answered. */
        function pendingPageTwo(): void {
            click(tab('Closed'));
            serveLists([], []);
            click(tab('Waiting'));
            toPageTwo();
        }

        /** Page 2 of the Closed tab, its read answered. */
        function closedPageTwo(): void {
            click(tab('Closed'));
            toPageTwo();
        }

        beforeEach(() => {
            // debounceTime reads Date.now, so the clock moves with the timers.
            vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'setInterval', 'clearInterval', 'Date'] });
        });

        // Each change starts on page 2, so the read shows it goes back to the first page.
        it.each([
            {
                change: 'search, trimmed',
                act: () => {
                    pendingPageTwo();
                    typeSearch('  Refund  ');
                },
                expected: { ...PENDING_DEFAULTS, search: 'Refund' },
            },
            {
                change: 'type filter',
                act: () => {
                    pendingPageTwo();
                    pick('approvals-type-filter', 'Text reply');
                },
                expected: { ...PENDING_DEFAULTS, response_type: 'text' },
            },
            {
                change: 'sort on Waiting',
                act: () => {
                    pendingPageTwo();
                    click(byTestId('approvals-sort'));
                },
                expected: { ...PENDING_DEFAULTS, order: 'newest' },
            },
            {
                change: 'sort on Closed',
                act: () => {
                    closedPageTwo();
                    click(byTestId('approvals-sort'));
                },
                expected: { ...CLOSED_DEFAULTS, order: 'oldest' },
            },
            {
                change: 'rows per page',
                act: () => {
                    pendingPageTwo();
                    stepRowsPerPageUp();
                },
                expected: { ...PENDING_DEFAULTS, limit: '30' },
            },
            {
                change: 'Closed tab',
                act: () => {
                    pendingPageTwo();
                    click(tab('Closed'));
                },
                expected: CLOSED_DEFAULTS,
            },
            {
                change: 'Closed status filter',
                act: () => {
                    closedPageTwo();
                    pick('approvals-status-filter', 'Approved');
                },
                expected: { ...CLOSED_DEFAULTS, decided_status: 'approved' },
            },
            {
                change: 'back to Waiting with a Closed status filter set',
                act: () => {
                    click(tab('Closed'));
                    serveLists([], []);
                    pick('approvals-status-filter', 'Approved');
                    toPageTwo();
                    click(tab('Waiting'));
                },
                expected: PENDING_DEFAULTS,
            },
        ])('reads the first page with the toolbar as it is after a change: $change', ({ act, expected }) => {
            act();

            const read = httpMock.expectOne(isListRead);
            expect(paramsOf(read.request)).toEqual(expected);
        });

        it('goes back to page 1 and reads it again once the last open row of page 2 is decided', () => {
            click(tab('Closed'));
            serveLists([], []);
            click(tab('Waiting'));
            const firstPage = Array.from({ length: DEFAULT_PAGE_SIZE }, (_, index) => ({
                ...OPEN_ROW,
                id: 100 + index,
                message: `Request ${index}`,
            }));
            // One request more than a page holds.
            httpMock.expectOne(isListRead).flush(page(firstPage, { count: DEFAULT_PAGE_SIZE + 1 }));
            fixture.detectChanges();

            click(byTestId('approvals-pagination').querySelector<HTMLElement>('[aria-label="Page 2"]')!);
            const secondPageRead = httpMock.expectOne(isListRead);
            expect(paramsOf(secondPageRead.request)['offset']).toBe('20');
            secondPageRead.flush(page([OPEN_ROW], { count: DEFAULT_PAGE_SIZE + 1 }));
            fixture.detectChanges();

            click(button('Approve')!);
            httpMock.expectOne(isDecide).flush({ ...OPEN_ROW, status: 'approved' });
            fixture.detectChanges();

            const reread = httpMock.expectOne(isListRead);
            expect(paramsOf(reread.request)).toEqual(PENDING_DEFAULTS);
            reread.flush(page(firstPage, { count: DEFAULT_PAGE_SIZE }));
            fixture.detectChanges();
            expect(element().textContent).toContain('Request 0');
        });

        describe('live updates', () => {
            const opened = (requestId: number) => ({
                request_id: requestId,
                event: 'opened',
                status: 'pending',
                decided_by_display: null,
            });
            const closedElsewhere = (requestId: number, status: string, decidedBy: string | null) => ({
                request_id: requestId,
                event: 'closed',
                status,
                decided_by_display: decidedBy,
            });

            function waitLong(): void {
                vi.advanceTimersByTime(LONG_WAIT_MS);
                fixture.detectChanges();
            }

            it('reads the page it shows again, with its search, order and offset, once for events that come together', () => {
                typeSearch('Refund');
                httpMock.expectOne(isListRead).flush(page([OPEN_ROW], { count: 3 * DEFAULT_PAGE_SIZE }));
                fixture.detectChanges();
                click(byTestId('approvals-sort'));
                httpMock.expectOne(isListRead).flush(page([OPEN_ROW], { count: 3 * DEFAULT_PAGE_SIZE }));
                fixture.detectChanges();
                click(byTestId('approvals-pagination').querySelector<HTMLElement>('[aria-label="Page 2"]')!);
                httpMock.expectOne(isListRead).flush(page([OPEN_ROW], { count: 3 * DEFAULT_PAGE_SIZE }));
                fixture.detectChanges();

                const stream = FakeEventSource.latest();
                stream.emit('approval', opened(51));
                stream.emit('approval', opened(52));
                waitLong();

                expect(httpMock.match(isListRead).map((read) => paramsOf(read.request))).toEqual([
                    { ...PENDING_DEFAULTS, search: 'Refund', order: 'newest', offset: '20' },
                ]);
            });

            /** The list reads waiting now, by their params; they are answered so the next check starts clean. */
            function readsNow(): Record<string, string | null>[] {
                const reads = httpMock.match(isListRead);
                for (const read of reads) read.flush(page([OPEN_ROW]));
                fixture.detectChanges();
                return reads.map((read) => paramsOf(read.request));
            }

            function streamUrl(ticket: string): string {
                return `/api/approval-requests/subscribe/${ACTIVE_ORG_ID}/?ticket=${ticket}`;
            }

            function setTabHidden(hidden: boolean): void {
                Object.defineProperty(document, 'hidden', { configurable: true, value: hidden });
                Object.defineProperty(document, 'visibilityState', {
                    configurable: true,
                    value: hidden ? 'hidden' : 'visible',
                });
                document.dispatchEvent(new Event('visibilitychange'));
                fixture.detectChanges();
            }

            /** The row showing `message`, found by what the approver reads. */
            function rowShowing(message: string): HTMLElement {
                const found = Array.from(element().querySelectorAll<HTMLElement>('li')).find((entry) =>
                    entry.textContent?.includes(message)
                );
                expect(found, `row ${message}`).toBeDefined();
                return found!;
            }

            afterEach(() => {
                // Back to the jsdom getters on Document.prototype.
                delete (document as { hidden?: boolean }).hidden;
                delete (document as { visibilityState?: string }).visibilityState;
            });

            // Events sent while no stream was open are lost, so every ready reads the page again.
            it('reads the page again on every ready: the first one, and after an error a new stream with a new ticket', () => {
                const first = FakeEventSource.latest();
                expect(first.url).toBe(streamUrl('ticket-1'));

                first.emit('ready', {});
                waitLong();
                expect(readsNow()).toEqual([PENDING_DEFAULTS]);

                first.fail();
                waitLong();

                const second = FakeEventSource.latest();
                expect(second).not.toBe(first);
                expect(second.url).toBe(streamUrl('ticket-2'));

                second.emit('ready', {});
                waitLong();

                expect(readsNow()).toEqual([PENDING_DEFAULTS]);
            });

            it.each([
                { state: 'an open stream', before: () => undefined },
                { state: 'a reconnect waiting', before: () => FakeEventSource.latest().fail() },
            ])(
                'closes the stream while the tab is hidden, with $state, and opens a new one that reads the page when it shows again',
                ({ before }) => {
                    const first = FakeEventSource.latest();
                    before();

                    setTabHidden(true);
                    waitLong();

                    expect(first.closed).toBe(true);
                    expect(FakeEventSource.instances).toEqual([first]);

                    setTabHidden(false);
                    const reopened = FakeEventSource.latest();
                    expect(reopened).not.toBe(first);
                    expect(reopened.closed).toBe(false);
                    expect(reopened.url).toBe(streamUrl('ticket-2'));

                    reopened.emit('ready', {});
                    waitLong();

                    expect(readsNow()).toEqual([PENDING_DEFAULTS]);
                }
            );

            it('closes the stream when the page is left', () => {
                const stream = FakeEventSource.latest();

                fixture.destroy();

                expect(stream.closed).toBe(true);
            });

            it('opens no new stream after the page is left while a reconnect waits', () => {
                const first = FakeEventSource.latest();
                first.fail();

                fixture.destroy();
                vi.advanceTimersByTime(LONG_WAIT_MS);

                expect(FakeEventSource.instances).toEqual([first]);
            });

            it('keeps the comment typed on a row on screen while a live update reads the page again', () => {
                const second = { ...OPEN_ROW, id: 32, message: 'Approve the second refund?' };
                writeComment('Looks fine');

                FakeEventSource.latest().emit('approval', opened(32));
                waitLong();
                expect(rowShowing(OPEN_ROW.message).querySelector('textarea')?.value).toBe('Looks fine');

                httpMock.expectOne(isListRead).flush(page([OPEN_ROW, second]));
                fixture.detectChanges();

                expect(rowShowing(second.message)).toBeDefined();
                expect(rowShowing(OPEN_ROW.message).querySelector('textarea')?.value).toBe('Looks fine');
            });

            it('warns of nothing when the request that closes is the one the approver just decided', () => {
                writeComment('Looks fine');
                click(button('Approve')!);
                const decide = httpMock.expectOne(isDecide);

                FakeEventSource.latest().emit('approval', closedElsewhere(OPEN_ROW.id, 'approved', 'Mia Member'));
                waitLong();
                serveLists([], []);
                decide.flush({ ...OPEN_ROW, status: 'approved', decided_by_display: 'Mia Member' });
                fixture.detectChanges();

                expect(toast.warning).not.toHaveBeenCalled();
            });

            it('shows the last page that still has rows when a live update empties the page shown', () => {
                const row = (id: number) => ({ ...OPEN_ROW, id, message: `Request ${id}` });
                click(tab('Closed'));
                serveLists([], []);
                click(tab('Waiting'));
                const fullPage = Array.from({ length: DEFAULT_PAGE_SIZE }, (_, index) => row(100 + index));
                httpMock.expectOne(isListRead).flush(page(fullPage, { count: 2 * DEFAULT_PAGE_SIZE + 1 }));
                fixture.detectChanges();
                click(byTestId('approvals-pagination').querySelector<HTMLElement>('[aria-label="Page 3"]')!);
                httpMock.expectOne(isListRead).flush(page([row(200)], { count: 2 * DEFAULT_PAGE_SIZE + 1 }));
                fixture.detectChanges();

                FakeEventSource.latest().emit('approval', closedElsewhere(200, 'approved', 'Zoe Admin'));
                waitLong();
                const reload = httpMock.expectOne(isListRead);
                expect(paramsOf(reload.request)['offset']).toBe('40');
                reload.flush(page([], { count: 2 * DEFAULT_PAGE_SIZE }));
                fixture.detectChanges();

                const lastPageWithRows = httpMock.expectOne(isListRead);
                expect(paramsOf(lastPageWithRows.request)).toEqual({ ...PENDING_DEFAULTS, offset: '20' });
                lastPageWithRows.flush(page([row(120)], { count: 2 * DEFAULT_PAGE_SIZE }));
                fixture.detectChanges();
                expect(element().textContent).toContain('Request 120');
            });

            // Row 31 holds what the approver typed or picked; row 32 holds nothing.
            it.each([
                {
                    input: 'a typed comment',
                    row: OPEN_ROW,
                    fill: () => writeComment('Looks fine'),
                    status: 'approved',
                    deciders: ['Zoe Admin', 'Liam Lee'],
                    shown: 'Zoe Admin',
                },
                {
                    input: 'a picked option',
                    row: ONE_ANSWER_ROW,
                    fill: () => choose('Partial refund'),
                    status: 'timed_out',
                    deciders: [null, null],
                    shown: null,
                },
                {
                    input: 'a typed answer',
                    row: TEXT_ROW,
                    fill: () => typeAnswer('Refund the shipping only'),
                    status: 'cancelled',
                    deciders: [null, null],
                    shown: null,
                },
            ])(
                'warns once, for the row with $input, when requests close elsewhere: $status',
                ({ row, fill, status, deciders, shown }) => {
                    showOpenRows([row, { ...row, id: 32, message: 'Approve the second refund?' }]);
                    fill();

                    const stream = FakeEventSource.latest();
                    stream.emit('approval', closedElsewhere(31, status, deciders[0]));
                    stream.emit('approval', closedElsewhere(32, status, deciders[1]));
                    waitLong();
                    serveLists([], []);

                    expect(toast.warning).toHaveBeenCalledTimes(1);
                    if (shown) {
                        expect(JSON.stringify(toast.warning.mock.calls)).toContain(shown);
                        expect(JSON.stringify(toast.warning.mock.calls)).not.toContain(deciders[1]);
                    }
                }
            );
        });
    });
});
