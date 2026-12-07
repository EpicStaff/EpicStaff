import { HttpErrorResponse } from '@angular/common/http';
import { signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { ConfirmationDialogService } from '@shared/components';
import { ActionCode, ResourceCode } from '@shared/models';
import { Observable, of, Subject, throwError } from 'rxjs';

import { ActiveOrgService } from '../../../../services/auth/active-org.service';
import { PermissionsService } from '../../../../services/auth/permissions.service';
import { ProfileService } from '../../../../services/auth/profile.service';
import { ToastService } from '../../../../services/notifications';
import { ChatConversation, ChatConversationPage, ChatInboxSection } from '../../models/chat.model';
import { ChatApiService, ConversationListParams } from '../../services/chat-api.service';
import { ChatInboxStreamService } from '../../services/chat-inbox-stream.service';
import { ConversationListPreferencesService } from '../../services/conversation-list-preferences.service';
import { ConversationListSection } from '../../utils/conversation-list-tab.util';
import { CONVERSATION_SECTIONS } from '../../utils/conversation-section.util';
import { SEARCH_DEBOUNCE_MS } from '../conversation-list-toolbar/conversation-list-toolbar.component';
import { ConversationListComponent } from './conversation-list.component';
import { ConversationListStore } from './conversation-list.store';

const PREFERENCES_KEY = 'chat:conversationList';

// The rows' Take over button collapses its label on overflow, which jsdom cannot measure.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

/** Records every observer, so a spec can report a section's end scrolling into view. */
class IntersectionObserverStub {
    static instances: IntersectionObserverStub[] = [];
    readonly observed: Element[] = [];
    disconnected = false;

    constructor(
        private readonly callback: (entries: Partial<IntersectionObserverEntry>[]) => void,
        readonly options?: IntersectionObserverInit
    ) {
        IntersectionObserverStub.instances.push(this);
    }

    observe(target: Element): void {
        this.observed.push(target);
    }

    disconnect(): void {
        this.disconnected = true;
    }

    /** The live observers' sentinels of `section` enter the view. */
    static scrollIntoView(section: ConversationListSection): void {
        for (const observer of IntersectionObserverStub.instances.filter((instance) => !instance.disconnected)) {
            const targets = observer.observed.filter(
                (target) => (target as HTMLElement).dataset['section'] === section
            );
            if (targets.length) observer.callback(targets.map((target) => ({ target, isIntersecting: true })));
        }
    }
}

const row = (overrides: Partial<ChatConversation>): ChatConversation => ({
    id: 'c-1',
    binding_id: 'b-1',
    visitor_number: 1,
    chat_user_id: null,
    mode: 'bot',
    state: 'idle',
    is_test: false,
    assigned_operator_id: null,
    assigned_operator_name: null,
    tokens_used: 0,
    turns: 0,
    tokens_today: 0,
    turns_today: 0,
    last_message_at: '2026-10-10T10:00:00Z',
    last_message_preview: 'hello',
    last_message_role: 'user',
    last_message_author_user_id: null,
    last_message_author_name: null,
    handoff_reason: '',
    handoff_at: null,
    claimed_at: null,
    visitor_waiting_since: null,
    status: 'open',
    close_reason: null,
    closed_at: null,
    closed_by_user_id: null,
    closed_by_name: null,
    ...overrides,
});

const handedOff = (id: string, handoffAt: string, overrides: Partial<ChatConversation> = {}): ChatConversation =>
    row({
        id,
        mode: 'awaiting_human',
        handoff_at: handoffAt,
        visitor_waiting_since: handoffAt,
        last_message_preview: id,
        ...overrides,
    });

/** Taken by an operator who answered last: In progress. */
const answered = (id: string, lastMessageAt: string, overrides: Partial<ChatConversation> = {}): ChatConversation =>
    row({
        id,
        mode: 'human',
        assigned_operator_id: 7,
        handoff_at: '2026-10-10T07:00:00Z',
        last_message_at: lastMessageAt,
        last_message_role: 'operator',
        last_message_preview: id,
        ...overrides,
    });

const page = (results: ChatConversation[], next_cursor: string | null = null): Observable<ChatConversationPage> =>
    of({ results, next_cursor });

/** Every parameter the column sends for a section, with what it sends when nothing is chosen. */
const listParams = (
    section: ChatInboxSection,
    overrides: Partial<ConversationListParams> = {}
): ConversationListParams => ({
    section,
    binding: null,
    cursor: null,
    mine: false,
    order: 'newest',
    q: '',
    ...overrides,
});

const fullPermissions = (resource: ResourceCode, action: ActionCode): boolean =>
    resource === ResourceCode.Chats && (action === ActionCode.Use || action === ActionCode.Create);

describe('ConversationListComponent', () => {
    let fixture: ComponentFixture<ConversationListComponent>;
    const conversationUpdated$ = new Subject<ChatConversation>();
    let nextPages: Partial<Record<ChatInboxSection, Observable<ChatConversationPage>>> = {};
    const readyEpoch = signal(0);
    const chatInboxStream = {
        conversationUpdated$,
        readyEpoch,
        waitingCountFor: vi.fn(() => 0),
    };
    const chatApi = {
        getBindings: vi.fn(() => of([])),
        // By default Bot holds one conversation and every other section is empty.
        getConversations: vi.fn((params: ConversationListParams): Observable<ChatConversationPage> => {
            const answer = nextPages[params.section];
            if (answer) {
                delete nextPages[params.section];
                return answer;
            }
            return page(params.section === 'bot' ? [row({ id: 'c-1' })] : []);
        }),
        claim: vi.fn(),
        release: vi.fn(),
    };
    const permissions: { can: (resource: ResourceCode, action: ActionCode) => boolean } = { can: fullPermissions };

    const host = (): HTMLElement => fixture.nativeElement as HTMLElement;
    const store = (): ConversationListStore => fixture.debugElement.injector.get(ConversationListStore);
    const ids = (section: ChatInboxSection): string[] =>
        store()
            .lists()
            [section].rows.map((item) => item.id);
    const headerButton = (label: string): HTMLButtonElement =>
        Array.from(host().querySelectorAll<HTMLButtonElement>('.conversation-section-header')).find(
            (button) => button.querySelector('.conversation-section-header__label')?.textContent?.trim() === label
        )!;
    const requestedSections = (): ChatInboxSection[] =>
        chatApi.getConversations.mock.calls.map(([params]) => params.section);
    const searchField = (): HTMLInputElement =>
        host().querySelector<HTMLInputElement>('app-conversation-list-toolbar input')!;
    const toolbarButton = (label: string): HTMLButtonElement | undefined =>
        Array.from(host().querySelectorAll<HTMLButtonElement>('app-conversation-list-toolbar button')).find(
            (button) => button.textContent?.trim() === label
        );
    const tabButton = (label: string): HTMLButtonElement =>
        Array.from(host().querySelectorAll<HTMLButtonElement>('app-conversation-list-tabs button')).find((button) =>
            button.textContent?.trim().startsWith(label)
        )!;
    const expandedSections = (): ConversationListSection[] =>
        store()
            .view()
            .filter(({ isExpanded }) => isExpanded)
            .map(({ section }) => section.id);
    const listedSections = (): ConversationListSection[] =>
        store()
            .view()
            .map(({ section }) => section.id);
    const sentParams = (): ConversationListParams[] => chatApi.getConversations.mock.calls.map(([params]) => params);
    const sentinels = (): string[] =>
        Array.from(host().querySelectorAll<HTMLElement>('.conversation-list__sentinel')).map(
            (sentinel) => sentinel.dataset['section'] ?? ''
        );

    /** Types into the search field as a user would, and lets typing settle (fake timers): the search goes out. */
    function search(value: string): void {
        const field = searchField();
        field.value = value;
        field.dispatchEvent(new Event('input'));
        fixture.detectChanges();
        vi.advanceTimersByTime(SEARCH_DEBOUNCE_MS);
        fixture.detectChanges();
    }

    function click(button: HTMLButtonElement | undefined): void {
        button!.click();
        fixture.detectChanges();
    }

    type SectionPages = Partial<Record<ChatInboxSection, Observable<ChatConversationPage>>>;

    /** The next load answers the server lists of `sections`: each with its page in `pages`, else with nothing. */
    function answerNextLoad(pages: SectionPages, sections: ConversationListSection[] = expandedSections()): void {
        const lists = new Set(sections.map((section) => CONVERSATION_SECTIONS.find(({ id }) => id === section)!.list));
        nextPages = Object.fromEntries([...lists].map((list) => [list, pages[list] ?? page([])]));
    }

    function showEverySection(): void {
        for (const section of ['waiting', 'in_progress', 'bot', 'closed'] as const) store().openForColumn(section);
        fixture.detectChanges();
    }

    function reloadWith(pages: SectionPages): void {
        answerNextLoad(pages);
        readyEpoch.update((value) => value + 1);
        fixture.detectChanges();
    }

    function scopeTo(bindingId: string): void {
        fixture.componentRef.setInput('bindingId', bindingId);
        fixture.detectChanges();
    }

    function toggle(label: string): void {
        headerButton(label).click();
        fixture.detectChanges();
    }

    function scrollToEndOf(section: ConversationListSection): void {
        IntersectionObserverStub.scrollIntoView(section);
        fixture.detectChanges();
    }

    /** A fresh column, after the permissions it is created with are set. */
    function recreateColumn(): void {
        chatApi.getConversations.mockClear();
        fixture = TestBed.createComponent(ConversationListComponent);
        fixture.detectChanges();
    }

    beforeEach(() => {
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        vi.stubGlobal('IntersectionObserver', IntersectionObserverStub);
        IntersectionObserverStub.instances = [];
        vi.clearAllMocks();
        localStorage.clear();
        nextPages = {};
        permissions.can = fullPermissions;
        // A user who keeps only Waiting open, and only Tests on Bot Testing: one list to answer per tab.
        localStorage.setItem(
            PREFERENCES_KEY,
            JSON.stringify({ openSections: ['waiting'], openTestingSections: ['test_open'] })
        );
        TestBed.configureTestingModule({
            imports: [ConversationListComponent],
            providers: [
                { provide: ChatApiService, useValue: chatApi },
                { provide: ChatInboxStreamService, useValue: chatInboxStream },
                { provide: PermissionsService, useValue: permissions },
                { provide: ConfirmationDialogService, useValue: { confirm: vi.fn() } },
                { provide: ToastService, useValue: { error: vi.fn() } },
                { provide: ProfileService, useValue: { currentUserSignal: signal({ id: 3 }) } },
            ],
        });
        TestBed.inject(ActiveOrgService).set(1);
        fixture = TestBed.createComponent(ConversationListComponent);
        fixture.detectChanges();
    });

    afterEach(() => {
        vi.useRealTimers();
        vi.restoreAllMocks();
        vi.unstubAllGlobals();
        localStorage.clear();
    });

    it('moves live rows between sections: handoff to the end of Waiting, answer to In progress, visitor back to Waiting, release to Bot, close out', () => {
        showEverySection();
        reloadWith({
            waiting: page([handedOff('h-1', '2026-10-10T08:00:00Z'), handedOff('h-2', '2026-10-10T09:00:00Z')]),
            in_progress: page([answered('p-1', '2026-10-10T09:00:00Z')]),
            bot: page([row({ id: 'c-1' })]),
        });

        conversationUpdated$.next(handedOff('c-1', '2026-10-10T11:00:00Z'));
        expect(ids('bot')).toEqual([]);
        expect(ids('waiting')).toEqual(['h-1', 'h-2', 'c-1']);

        conversationUpdated$.next(answered('h-1', '2026-10-10T12:00:00Z'));
        expect(ids('waiting')).toEqual(['h-2', 'c-1']);
        expect(ids('in_progress')).toEqual(['h-1', 'p-1']);

        conversationUpdated$.next(
            answered('h-1', '2026-10-10T12:05:00Z', { visitor_waiting_since: '2026-10-10T12:05:00Z' })
        );
        expect(ids('waiting')).toContain('h-1');
        expect(ids('in_progress')).toEqual(['p-1']);

        conversationUpdated$.next(row({ id: 'p-1', last_message_at: '2026-10-10T12:10:00Z' }));
        expect(ids('in_progress')).toEqual([]);
        expect(ids('bot')).toEqual(['p-1']);

        conversationUpdated$.next(
            row({ id: 'p-1', status: 'closed', close_reason: 'resolved', closed_at: '2026-10-10T12:20:00Z' })
        );
        expect(ids('bot')).toEqual([]);
        expect(ids('closed')).toEqual(['p-1']);
    });

    it('reloads the open sections for the chosen desk and lists only live rows of that desk', () => {
        toggle('In progress');
        chatApi.getConversations.mockClear();
        scopeTo('b-2');
        expect(sentParams()).toEqual([
            listParams('waiting', { binding: 'b-2' }),
            listParams('in_progress', { binding: 'b-2' }),
        ]);

        conversationUpdated$.next(handedOff('h-1', '2026-10-10T08:00:00Z', { binding_id: 'b-1' }));
        conversationUpdated$.next(handedOff('h-2', '2026-10-10T09:00:00Z', { binding_id: 'b-2' }));
        expect(ids('waiting')).toEqual(['h-2']);
    });

    it('pages with the cursor, lists a row two pages return once (later page wins), and keeps a newer streamed copy', () => {
        toggle('Bot');
        reloadWith({
            bot: page(
                [
                    row({ id: 'c-1', last_message_preview: 'first copy' }),
                    row({ id: 'c-2', last_message_at: '2026-10-10T09:00:00Z' }),
                ],
                'cursor-2'
            ),
        });
        conversationUpdated$.next(
            row({ id: 'c-4', last_message_at: '2026-10-10T12:00:00Z', last_message_preview: 'live' })
        );

        chatApi.getConversations.mockReturnValueOnce(
            page([
                row({ id: 'c-1', last_message_preview: 'later copy' }),
                row({ id: 'c-3', last_message_at: '2026-10-10T08:00:00Z' }),
                row({ id: 'c-4', last_message_at: '2026-10-10T07:00:00Z', last_message_preview: 'stale' }),
            ])
        );
        scrollToEndOf('bot');

        expect(chatApi.getConversations).toHaveBeenLastCalledWith(listParams('bot', { cursor: 'cursor-2' }));
        expect(ids('bot')).toEqual(['c-4', 'c-1', 'c-2', 'c-3']);
        expect(store().findRow('c-1')?.last_message_preview).toBe('later copy');
        expect(store().findRow('c-4')?.last_message_preview).toBe('live');
    });

    it('searches every section, updates found rows in place and drops one that changes section or holder', () => {
        vi.useFakeTimers();
        chatApi.getConversations.mockClear();
        answerNextLoad(
            {
                waiting: page([handedOff('h-1', '2026-10-10T08:00:00Z')]),
                in_progress: page([answered('p-1', '2026-10-10T09:00:00Z')]),
                bot: page([row({ id: 'c-1' })]),
            },
            listedSections()
        );
        search('anna');
        expect(sentParams()).toEqual([
            listParams('waiting', { q: 'anna' }),
            listParams('in_progress', { q: 'anna' }),
            listParams('closed', { q: 'anna' }),
            listParams('bot', { q: 'anna' }),
        ]);

        conversationUpdated$.next(row({ id: 'c-1', last_message_preview: 'updated' }));
        // Released to the bot: the search matched it in In progress, it may not in Bot.
        conversationUpdated$.next(row({ id: 'p-1', last_message_at: '2026-10-10T12:00:00Z' }));
        // Taken over by another operator: still waiting, but no longer for whoever the search matched.
        conversationUpdated$.next(handedOff('h-1', '2026-10-10T08:00:00Z', { mode: 'human', assigned_operator_id: 9 }));
        // Never added live while searching.
        conversationUpdated$.next(handedOff('c-8', '2026-10-10T12:00:00Z'));

        expect(ids('bot')).toEqual(['c-1']);
        expect(store().findRow('c-1')?.last_message_preview).toBe('updated');
        expect(ids('in_progress')).toEqual([]);
        expect(ids('waiting')).toEqual([]);
    });

    it("lists only the user's Waiting and In progress under Mine, sent as mine, and remembers it", () => {
        chatApi.getConversations.mockClear();
        chatApi.getConversations.mockReturnValueOnce(
            page([handedOff('h-1', '2026-10-10T08:00:00Z', { mode: 'human', assigned_operator_id: 3 })])
        );

        click(toolbarButton('Mine'));

        expect(sentParams()).toEqual([listParams('waiting', { mine: true })]);
        expect(listedSections()).toEqual(['waiting', 'in_progress']);
        expect(TestBed.inject(ConversationListPreferencesService).isMineOnly()).toBe(true);

        conversationUpdated$.next(answered('p-1', '2026-10-10T10:00:00Z', { assigned_operator_id: 7 }));
        conversationUpdated$.next(answered('p-2', '2026-10-10T11:00:00Z', { assigned_operator_id: 3 }));
        conversationUpdated$.next(row({ id: 'c-5', last_message_at: '2026-10-10T12:00:00Z' }));
        expect(ids('in_progress')).toEqual(['p-2']);
        expect(ids('waiting')).toEqual(['h-1']);
        expect(ids('bot')).toEqual([]);

        // Mine is about Inbox: Bot Testing lists every test.
        chatApi.getConversations.mockClear();
        click(tabButton('Bot Testing'));
        expect(sentParams()).toEqual([listParams('test')]);
    });

    it('takes a waiting conversation over without opening it, forcing it after a confirm when another operator holds it', () => {
        const opened = vi.fn();
        fixture.componentInstance.selectedChange.subscribe(opened);
        reloadWith({ waiting: page([handedOff('h-1', '2026-10-10T08:00:00Z')]) });
        chatApi.claim
            .mockReturnValueOnce(
                throwError(
                    () =>
                        new HttpErrorResponse({
                            status: 409,
                            error: {
                                type: 'client_error',
                                errors: [{ code: 'claimed_by_other', detail: 'held', attr: null, context: null }],
                            },
                        })
                )
            )
            .mockReturnValueOnce(
                of(handedOff('h-1', '2026-10-10T08:00:00Z', { mode: 'human', assigned_operator_id: 3 }))
            );
        vi.mocked(TestBed.inject(ConfirmationDialogService).confirm).mockReturnValueOnce(of(true));

        click(host().querySelector<HTMLButtonElement>('.conversation-row__take-over button')!);

        expect(chatApi.claim.mock.calls).toEqual([['h-1'], ['h-1', true]]);
        expect(store().findRow('h-1')?.assigned_operator_id).toBe(3);
        expect(opened).not.toHaveBeenCalled();
    });

    it('offers no Take over or Mine without chats use, and a remembered Mine is not sent', () => {
        TestBed.inject(ConversationListPreferencesService).setMineOnly(true);
        permissions.can = () => false;
        nextPages = { waiting: page([handedOff('h-1', '2026-10-10T08:00:00Z')]) };
        recreateColumn();

        expect(ids('waiting')).toEqual(['h-1']);
        expect(host().querySelector('.conversation-row__take-over')).toBeNull();
        expect(toolbarButton('Mine')).toBeUndefined();
        expect(sentParams().every(({ mine }) => mine === false)).toBe(true);
    });

    it('stays on Inbox and requests no tests without chats create', () => {
        TestBed.inject(ConversationListPreferencesService).setTab('testing');
        permissions.can = (resource, action) =>
            resource === ResourceCode.Chats && (action === ActionCode.Read || action === ActionCode.Use);
        recreateColumn();

        click(tabButton('Bot Testing'));
        fixture.componentInstance.reveal('test_open');
        fixture.detectChanges();

        expect(listedSections()).toEqual(['waiting', 'in_progress', 'bot', 'closed']);
        expect(requestedSections()).not.toContain('test');
    });

    it("loads a section's next page when its end scrolls into view, one request at a time, and stops after the last", () => {
        showEverySection();
        reloadWith({
            waiting: page([handedOff('h-1', '2026-10-10T08:00:00Z')], 'waiting-2'),
            bot: page([row({ id: 'c-1' })], 'bot-2'),
        });
        expect(sentinels()).toEqual(['waiting', 'bot']);

        const more$ = new Subject<ChatConversationPage>();
        chatApi.getConversations.mockReturnValueOnce(more$);
        scrollToEndOf('bot');
        expect(chatApi.getConversations).toHaveBeenLastCalledWith(listParams('bot', { cursor: 'bot-2' }));
        // While it loads, its end is not watched: scrolling there again sends nothing.
        expect(sentinels()).toEqual(['waiting']);
        const calls = chatApi.getConversations.mock.calls.length;
        scrollToEndOf('bot');
        expect(chatApi.getConversations.mock.calls.length).toBe(calls);

        more$.next({ results: [row({ id: 'c-2', last_message_at: '2026-10-10T09:00:00Z' })], next_cursor: 'bot-3' });
        fixture.detectChanges();
        expect(ids('bot')).toEqual(['c-1', 'c-2']);
        expect(sentinels()).toEqual(['waiting', 'bot']);

        chatApi.getConversations.mockReturnValueOnce(page([]));
        scrollToEndOf('bot');
        expect(chatApi.getConversations).toHaveBeenLastCalledWith(listParams('bot', { cursor: 'bot-3' }));
        expect(sentinels()).toEqual(['waiting']);
    });

    it('keeps a wait that starts while the next page is in flight', () => {
        reloadWith({ waiting: page([handedOff('h-1', '2026-10-10T08:00:00Z')], 'waiting-2') });
        const more$ = new Subject<ChatConversationPage>();
        chatApi.getConversations.mockReturnValueOnce(more$);
        scrollToEndOf('waiting');

        conversationUpdated$.next(handedOff('c-5', '2026-10-10T11:00:00Z'));
        more$.next({ results: [handedOff('h-2', '2026-10-10T09:00:00Z')], next_cursor: null });

        expect(ids('waiting')).toEqual(['h-1', 'h-2', 'c-5']);
    });

    it('keeps the rows shown while a reconnect reload is in flight, then merges streamed and fetched rows', () => {
        const page$ = new Subject<ChatConversationPage>();
        toggle('Bot');
        reloadWith({ bot: page$ });
        expect(ids('bot')).toEqual(['c-1']);

        conversationUpdated$.next(
            row({ id: 'c-7', last_message_at: '2026-10-10T11:00:00Z', last_message_preview: 'live' })
        );
        page$.next({
            next_cursor: null,
            results: [
                row({ id: 'c-5', last_message_preview: 'fresh' }),
                row({ id: 'c-7', last_message_at: '2026-10-10T09:00:00Z', last_message_preview: 'stale' }),
            ],
        });
        fixture.detectChanges();

        expect(ids('bot')).toEqual(['c-7', 'c-5']);
        expect(store().findRow('c-7')?.last_message_preview).toBe('live');
    });

    it('cancels a page still in flight when the desk changes, so its rows never land', () => {
        const stale$ = new Subject<ChatConversationPage>();
        toggle('Bot');
        reloadWith({ bot: stale$ });
        expect(stale$.observed).toBe(true);

        scopeTo('b-2');

        expect(stale$.observed).toBe(false);
        stale$.next({ results: [row({ id: 'c-stale' })], next_cursor: null });
        expect(ids('bot')).toEqual(['c-1']);
    });

    it("forgets what a folded section had loaded when the desk changes, and asks for the new desk's once opened", () => {
        toggle('In progress');
        toggle('In progress');
        chatApi.getConversations.mockClear();
        scopeTo('b-3');
        expect(sentParams()).toEqual([listParams('waiting', { binding: 'b-3' })]);

        toggle('In progress');
        expect(chatApi.getConversations).toHaveBeenLastCalledWith(listParams('in_progress', { binding: 'b-3' }));
    });

    it('keeps a row streamed while the search loads only when the search found it', () => {
        vi.useFakeTimers();
        const waiting$ = new Subject<ChatConversationPage>();
        answerNextLoad({ waiting: waiting$ }, listedSections());
        search('ada');

        conversationUpdated$.next(handedOff('c-7', '2026-10-10T11:00:00Z'));
        conversationUpdated$.next(handedOff('h-2', '2026-10-10T09:00:00Z', { last_message_preview: 'live' }));
        // Taken over by another operator before the page landed: the page's copy is the one the search matched.
        conversationUpdated$.next(handedOff('h-3', '2026-10-10T10:00:00Z', { mode: 'human', assigned_operator_id: 9 }));
        waiting$.next({
            results: [
                handedOff('h-1', '2026-10-10T08:00:00Z'),
                handedOff('h-2', '2026-10-10T09:00:00Z', { last_message_preview: 'stale' }),
                handedOff('h-3', '2026-10-10T10:00:00Z'),
            ],
            next_cursor: null,
        });
        fixture.detectChanges();

        // c-7 was never matched; h-2 kept its place and holder, so its newer copy wins; h-3 changed holder.
        expect(ids('waiting')).toEqual(['h-1', 'h-2']);
        expect(store().findRow('h-2')?.last_message_preview).toBe('live');
    });

    it('splits the tests on Bot Testing into open ones under Tests and closed ones under Closed, and lists none on Inbox', () => {
        const shownIn = (section: ConversationListSection): string[] =>
            Array.from(
                host().querySelectorAll<HTMLElement>(`.conversation-list__section[data-section="${section}"] [data-id]`)
            ).map((element) => element.dataset['id'] ?? '');
        answerNextLoad(
            {
                test: page([
                    row({ id: 't-open', is_test: true }),
                    row({
                        id: 't-closed',
                        is_test: true,
                        status: 'closed',
                        close_reason: 'resolved',
                        closed_at: '2026-10-10T12:00:00Z',
                        closed_by_user_id: 7,
                    }),
                ]),
            },
            ['test_open']
        );
        click(tabButton('Bot Testing'));
        expect(shownIn('test_open')).toEqual(['t-open']);

        toggle('Closed');
        expect(shownIn('test_closed')).toEqual(['t-closed']);
        expect(shownIn('test_open')).toEqual(['t-open']);

        click(tabButton('Inbox'));
        expect(host().querySelector('[data-id="t-open"], [data-id="t-closed"]')).toBeNull();
    });

    describe('for the page that opens conversations from the URL', () => {
        const lookUp = (id: string) => fixture.componentInstance.lookUp(id);

        it('says loading until what it shows has landed, then gives the row', () => {
            const waiting$ = new Subject<ChatConversationPage>();
            reloadWith({ waiting: waiting$ });
            expect(lookUp('c-5')).toBe('loading');

            waiting$.next({ results: [handedOff('c-5', '2026-10-10T08:00:00Z')], next_cursor: null });
            fixture.detectChanges();
            expect(lookUp('c-5')).toEqual(expect.objectContaining({ id: 'c-5' }));
        });

        it('says missing once a section failed: nothing more is coming, so the page asks the server by id', () => {
            showEverySection();
            const bot$ = new Subject<ChatConversationPage>();
            reloadWith({ waiting: throwError(() => new HttpErrorResponse({ status: 500 })), bot: bot$ });
            expect(lookUp('c-404')).toBe('loading');

            bot$.next({ results: [], next_cursor: null });
            fixture.detectChanges();
            expect(lookUp('c-404')).toBe('missing');
        });

        it('waits again for a failed section opened anew, which asks for it again', () => {
            reloadWith({ waiting: throwError(() => new HttpErrorResponse({ status: 500 })) });
            toggle('Waiting for a person');
            const waiting$ = new Subject<ChatConversationPage>();
            answerNextLoad({ waiting: waiting$ }, ['waiting']);
            toggle('Waiting for a person');
            expect(lookUp('c-5')).toBe('loading');

            waiting$.next({ results: [handedOff('c-5', '2026-10-10T08:00:00Z')], next_cursor: null });
            fixture.detectChanges();
            expect(lookUp('c-5')).toEqual(expect.objectContaining({ id: 'c-5' }));
        });

        it('says missing, not loading, when every section is folded: there is nothing open to wait for', () => {
            toggle('Waiting for a person');
            expect(lookUp('c-404')).toBe('missing');
        });
    });
});
