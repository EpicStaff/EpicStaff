import { HttpErrorResponse } from '@angular/common/http';
import { provideLocationMocks } from '@angular/common/testing';
import { NgZone, signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { MatTooltip } from '@angular/material/tooltip';
import { By } from '@angular/platform-browser';
import { provideRouter, Router } from '@angular/router';
import { ConfirmationDialogService } from '@shared/components';
import { ActionCode, ResourceCode } from '@shared/models';
import { defer, NEVER, Observable, of, Subject, throwError } from 'rxjs';

import { PhoneLayoutService } from '../../../../core/services/phone-layout.service';
import { ActiveOrgService } from '../../../../services/auth/active-org.service';
import { PermissionsService } from '../../../../services/auth/permissions.service';
import { ProfileService } from '../../../../services/auth/profile.service';
import { ToastService } from '../../../../services/notifications';
import {
    CHAT_BINDING_DEFAULTS,
    ChatBinding,
    ChatConversation,
    ChatConversationPage,
    ChatInboxMessageEvent,
    ChatInboxSection,
    ChatMyAlias,
    ChatOperatorMessage,
} from '../../models/chat.model';
import { CHAT_MESSAGES_PAGE_SIZE, ChatApiService, ConversationListParams } from '../../services/chat-api.service';
import { ChatBindingActionsService } from '../../services/chat-binding-actions.service';
import { ChatDesksStorageService } from '../../services/chat-desks-storage.service';
import { ChatInboxStreamService } from '../../services/chat-inbox-stream.service';
import { ConversationListPreferencesService } from '../../services/conversation-list-preferences.service';
import { DeskDrawerService } from '../../services/desk-drawer.service';
import { ChatPageComponent } from './chat-page.component';

class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

/** Records every observer so a spec can report the sentinel entering the thread viewport. */
class IntersectionObserverStub {
    static instances: IntersectionObserverStub[] = [];
    readonly observed: Element[] = [];
    disconnected = false;

    constructor(private readonly callback: (entries: Partial<IntersectionObserverEntry>[]) => void) {
        IntersectionObserverStub.instances.push(this);
    }

    observe(target: Element): void {
        this.observed.push(target);
    }

    disconnect(): void {
        this.disconnected = true;
    }

    intersect(): void {
        this.callback(this.observed.map((target) => ({ target, isIntersecting: true })));
    }

    /** The live observer of the current sentinel. */
    /** The live observer of the thread's older-messages sentinel (the conversations column has its own). */
    static current(): IntersectionObserverStub {
        return IntersectionObserverStub.instances
            .filter((instance) => !instance.disconnected)
            .filter((instance) => instance.observed.some((target) => target.classList.contains('thread__older')))
            .at(-1)!;
    }
}

const row = (overrides: Partial<ChatConversation>): ChatConversation => ({
    id: 'c-1',
    binding_id: 'b-1',
    mode: 'bot',
    state: 'idle',
    is_test: false,
    assigned_operator_id: null,
    tokens_used: 0,
    turns: 0,
    tokens_today: 0,
    turns_today: 0,
    last_message_at: '2026-10-10T10:00:00Z',
    last_message_preview: 'hello',
    handoff_reason: '',
    handoff_at: null,
    claimed_at: null,
    visitor_number: 1,
    chat_user_id: null,
    assigned_operator_name: null,
    last_message_role: 'user',
    last_message_author_user_id: null,
    last_message_author_name: null,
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

const page = (results: ChatConversation[], next_cursor: string | null = null): Observable<ChatConversationPage> =>
    of({ results, next_cursor });

const binding: ChatBinding = {
    ...CHAT_BINDING_DEFAULTS,
    response_time_seconds: 600,
    on_response_timeout: 'handback',
    handback_message: 'Back to the bot.',
    close_after_seconds: 86_400,
    id: 'b-1',
    org_id: 1,
    graph_id: 5,
    name: 'Support',
    bot_display_name: 'Support',
    public_key: 'pk',
    is_active: true,
    max_turns: 50,
    token_budget_per_conversation: 1000,
    daily_token_budget: 1_000_000,
    broken_reason: null,
    contract_errors: [],
    created_at: '',
    updated_at: '',
};

type Can = (resource: ResourceCode, action: ActionCode) => boolean;
const useAndCreate: Can = (resource, action) =>
    resource === ResourceCode.Chats && (action === ActionCode.Use || action === ActionCode.Create);

describe('ChatPageComponent', () => {
    // What the bindings endpoint returns; the desks storage loads it (the page only for a route desk it lacks).
    let serverBindings: ChatBinding[] = [];
    let fixture: ComponentFixture<ChatPageComponent>;
    let nextPages: Partial<Record<ChatInboxSection, Observable<ChatConversationPage>>> = {};
    let navigate: ReturnType<typeof vi.spyOn>;
    const conversationUpdated$ = new Subject<ChatConversation>();
    const messageCreated$ = new Subject<ChatInboxMessageEvent>();
    const readyEpoch = signal(0);
    // Wider than a phone unless a spec says otherwise.
    const isPhone = signal(false);
    const chatApi = {
        getBindings: vi.fn(() => of(serverBindings)),
        getMyAliases: vi.fn(() => of([] as ChatMyAlias[])),
        // By default Bot holds one conversation and every other section is empty.
        getConversations: vi.fn((params: ConversationListParams): Observable<ChatConversationPage> => {
            const answer = nextPages[params.section];
            if (answer) {
                delete nextPages[params.section];
                return answer;
            }
            return page(params.section === 'bot' ? [row({ id: 'c-1' })] : []);
        }),
        getMessages: vi.fn(() => of([] as ChatOperatorMessage[])),
        createTestConversation: vi.fn(),
        // Selecting a test conversation fetches its visitor token: by default the request has not answered yet.
        issueVisitorToken: vi.fn((): Observable<{ visitor_token: string }> => NEVER),
        sendAsVisitor: vi.fn(),
        // The desk's limits never arrive, so the composer checks nothing on the client.
        getVisitorConversation: vi.fn(() => NEVER),
        claim: vi.fn(),
        release: vi.fn(),
        close: vi.fn(),
        // The open conversation, fetched again on every ready after the first: by default it has not answered yet.
        getConversation: vi.fn((): Observable<ChatConversation> => NEVER),
        reply: vi.fn(),
    };
    const confirmation = { confirm: vi.fn() };
    const permissions: { can: Can } = { can: useAndCreate };
    const bindingActions = {
        pause: vi.fn(),
        resume: vi.fn(),
        delete: vi.fn(),
        copySnippet: vi.fn(),
        openSettings: vi.fn(),
        editMyAlias: vi.fn(),
    };

    function text(selector: string): string[] {
        const host: HTMLElement = fixture.nativeElement;
        return Array.from(host.querySelectorAll(selector)).map(
            (node) => node.textContent?.replace(/\s+/g, ' ').trim() ?? ''
        );
    }

    // Open: its rows shown, under an expanded header on Inbox, or Bot Testing's one section, which has none.
    const openSections = (): ChatInboxSection[] =>
        Array.from((fixture.nativeElement as HTMLElement).querySelectorAll<HTMLElement>('.conversation-list__section'))
            .filter(
                (section) => section.querySelector<HTMLElement>('.conversation-list__section-body')?.hidden === false
            )
            .map((section) => section.dataset['section'] as ChatInboxSection);
    /**
     * Create test chat, on Bot Testing: the column moves there first, as the user would; undefined where the user cannot
     * build desks (Bot Testing is aria-disabled: it stays focusable, so its reason can be read) or the button is not
     * offered.
     */
    function newTestChat(): HTMLButtonElement | undefined {
        const host = fixture.nativeElement as HTMLElement;
        const testing = Array.from(host.querySelectorAll<HTMLButtonElement>('app-conversation-list-tabs button')).find(
            (button) => button.textContent?.trim() === 'Bot Testing'
        );
        if (testing && testing.getAttribute('aria-disabled') !== 'true') {
            testing.click();
            fixture.detectChanges();
        }
        return host.querySelector<HTMLButtonElement>('.conversation-list-toolbar__new-test button') ?? undefined;
    }
    /** A reload requests the sections open now (only Waiting for a person at first): each answers its page, else nothing. */
    function reloadWith(pages: Partial<Record<ChatInboxSection, Observable<ChatConversationPage>>>): void {
        nextPages = Object.fromEntries(openSections().map((section) => [section, pages[section] ?? page([])]));
        readyEpoch.update((value) => value + 1);
        fixture.detectChanges();
    }

    const composerInput = (): HTMLTextAreaElement =>
        (fixture.nativeElement as HTMLElement).querySelector('.composer textarea') as HTMLTextAreaElement;

    function typeInComposer(value: string): void {
        const input = composerInput();
        input.value = value;
        input.dispatchEvent(new Event('input'));
        fixture.detectChanges();
    }

    // By its visible label, or by its name for an icon-only button (Settings).
    const headerButton = (label: string): HTMLButtonElement | undefined =>
        Array.from(
            (fixture.nativeElement as HTMLElement).querySelectorAll<HTMLButtonElement>('.header-actions button')
        ).find((button) => button.textContent?.trim() === label || button.getAttribute('aria-label') === label);

    /** The open conversation's ⋯ menu, opened as the user would; its items' labels. */
    function openThreadMenu(): string[] {
        (fixture.nativeElement.querySelector('.thread-header .chat-action-menu__trigger') as HTMLButtonElement).click();
        fixture.detectChanges();
        return Array.from(document.querySelectorAll<HTMLButtonElement>('.chat-action-menu__item')).map(
            (item) => item.textContent?.trim() ?? ''
        );
    }

    /** Closes the ⋯ menu that is open, as Escape does. */
    function closeMenu(): void {
        document.body.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
        fixture.detectChanges();
    }

    /** Picks Live or Paused in the desk status menu beside the title, as the user would. */
    function pickRunState(label: 'Live' | 'Paused'): void {
        (fixture.nativeElement.querySelector('.desk-toolbar .desk-status--button') as HTMLButtonElement).click();
        fixture.detectChanges();
        Array.from(document.querySelectorAll<HTMLButtonElement>('.desk-status-menu__item'))
            .find((item) => item.querySelector('.desk-status-menu__label')?.textContent?.trim() === label)!
            .click();
        fixture.detectChanges();
    }

    /** A button in the open conversation's header (its main action). */
    const threadAction = (label: string): HTMLButtonElement | undefined =>
        Array.from(
            (fixture.nativeElement as HTMLElement).querySelectorAll<HTMLButtonElement>(
                '.thread-header app-button button'
            )
        ).find((button) => button.textContent?.trim() === label);

    /** The route's binding id, as the router binds it; '' is the all-bindings inbox. */
    function scopeTo(bindingId: string): void {
        fixture.componentRef.setInput('bindingId', bindingId || undefined);
        fixture.detectChanges();
    }

    /** The server lists these desks and the storage has loaded them, as the desks shell does around the page. */
    function listBindings(bindings: ChatBinding[]): void {
        serverBindings = bindings;
        TestBed.inject(ChatDesksStorageService).reload();
    }

    /** A fresh page on desk b-1 for a user holding `can`: permissions are read as the page is created. */
    function openDeskAs(can: Can): void {
        permissions.can = can;
        fixture = TestBed.createComponent(ChatPageComponent);
        fixture.detectChanges();
        listBindings([binding]);
        scopeTo('b-1');
    }

    beforeEach(() => {
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        vi.stubGlobal('IntersectionObserver', IntersectionObserverStub);
        IntersectionObserverStub.instances = [];
        Element.prototype.scrollIntoView = vi.fn();
        vi.clearAllMocks();
        nextPages = {};
        serverBindings = [];
        permissions.can = useAndCreate;
        isPhone.set(false);
        TestBed.configureTestingModule({
            imports: [ChatPageComponent],
            providers: [
                provideRouter([]),
                // The page writes the open conversation to the URL: each spec gets a history of its own.
                provideLocationMocks(),
                { provide: ChatApiService, useValue: chatApi },
                { provide: ChatBindingActionsService, useValue: bindingActions },
                {
                    provide: ChatInboxStreamService,
                    useValue: {
                        conversationUpdated$,
                        messageCreated$,
                        readyEpoch,
                        status: signal('open'),
                        waitingCountFor: () => 0,
                    },
                },
                { provide: ProfileService, useValue: { currentUserSignal: signal({ id: 3 }) } },
                { provide: PermissionsService, useValue: permissions },
                { provide: ConfirmationDialogService, useValue: confirmation },
                { provide: ToastService, useValue: { error: vi.fn(), success: vi.fn() } },
                // The desks shell provides it around the page.
                DeskDrawerService,
                { provide: PhoneLayoutService, useValue: { isPhone } },
            ],
        });
        // Signed in to an org: the desks storage asks for nothing without one.
        TestBed.inject(ActiveOrgService).set(1);
        // Desk pages are not routed here; the open conversation's URL (navigateByUrl) is, against the root route.
        navigate = vi.spyOn(TestBed.inject(Router), 'navigate').mockResolvedValue(true);
        // The user keeps only Waiting open, and only Tests on Bot Testing: these specs are about the page, not the
        // sections, and each list open is one more request to answer.
        TestBed.inject(ConversationListPreferencesService).setOpenSections(['waiting']);
        TestBed.inject(ConversationListPreferencesService).setOpenTestingSections(['test_open']);
        fixture = TestBed.createComponent(ChatPageComponent);
        fixture.detectChanges();
    });

    afterEach(() => {
        vi.unstubAllGlobals();
        localStorage.clear();
        delete (Element.prototype as Partial<Element>).scrollIntoView;
    });

    it('gates the desk actions by the chats permissions', () => {
        openDeskAs(() => true);
        expect(headerButton('Settings')).toBeDefined();
        expect(headerButton('Delete desk')).toBeDefined();
        expect(fixture.nativeElement.querySelector('.desk-toolbar .desk-status--button')).not.toBeNull();

        openDeskAs(useAndCreate);
        expect(headerButton('Settings')).toBeUndefined();
        expect(headerButton('Delete desk')).toBeUndefined();
        expect(fixture.nativeElement.querySelector('.desk-toolbar .desk-status--button')).toBeNull();
        expect(headerButton('Copy install snippet')).toBeDefined();
        expect(newTestChat()).toBeDefined();

        openDeskAs((resource, action) => resource === ResourceCode.Chats && action === ActionCode.Use);
        expect(headerButton('Copy install snippet')).toBeUndefined();
        expect(newTestChat()).toBeUndefined();
        expect(headerButton('Operator name')).toBeDefined();

        openDeskAs(() => false);
        expect(headerButton('Operator name')).toBeUndefined();
    });

    it('sends the typed reply on Enter and adds it only to the thread it was sent on', () => {
        const reply$ = new Subject<ChatOperatorMessage>();
        chatApi.reply.mockReturnValueOnce(reply$);
        fixture.componentInstance.selectConversation(row({ id: 'c-1', mode: 'human', assigned_operator_id: 3 }));
        fixture.detectChanges();
        typeInComposer('for c-1');
        composerInput().dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter' }));
        expect(chatApi.reply).toHaveBeenCalledWith('c-1', 'for c-1');

        fixture.componentInstance.selectConversation(row({ id: 'c-2', mode: 'human', assigned_operator_id: 3 }));
        fixture.detectChanges();
        reply$.next({
            id: 'm-a',
            role: 'operator',
            content: 'for c-1',
            actions: null,
            action: null,
            session_id: null,
            created_at: '2026-10-10T10:02:00Z',
            author_user_id: 3,
            author_name: 'Ada Lovelace',
            visible_name: null,
        });
        fixture.detectChanges();

        expect(text('.message__content')).toEqual([]);
    });

    it('tests the route binding from Create test chat on Bot Testing, selects it and writes as the visitor', () => {
        const component = fixture.componentInstance;
        const created = row({
            id: 'c-9',
            binding_id: 'b-2',
            is_test: true,
            last_message_at: null,
            last_message_preview: '',
        });
        chatApi.createTestConversation.mockReturnValue(of({ visitor_token: 'vt-9', conversation: created }));
        chatApi.sendAsVisitor.mockReturnValue(of({ message_id: 'm-1', state: 'processing' }));
        listBindings([binding, { ...binding, id: 'b-2', name: 'Sales' }]);
        scopeTo('b-2');
        const host: HTMLElement = fixture.nativeElement;

        newTestChat()!.click();
        fixture.detectChanges();

        expect(chatApi.createTestConversation).toHaveBeenCalledWith('b-2');
        expect(component.selectedId()).toBe('c-9');
        // The test came with its visitor token: none is fetched.
        expect(chatApi.issueVisitorToken).not.toHaveBeenCalled();

        typeInComposer('hi');
        host.querySelector('.composer textarea')?.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter' }));
        expect(chatApi.sendAsVisitor).toHaveBeenCalledWith('c-9', 'vt-9', 'hi', {});
        expect(chatApi.reply).not.toHaveBeenCalled();
    });

    // Waiting for a person only: the other sections load once opened.
    it('lists only the route binding conversations', () => {
        chatApi.getConversations.mockClear();
        scopeTo('b-2');
        expect(chatApi.getConversations.mock.calls.map(([params]) => params.binding)).toEqual(['b-2']);
    });

    it('shows the all-bindings inbox unscoped, without Operator name, Settings, Copy install snippet, Pause or Test', () => {
        listBindings([binding]);
        fixture.detectChanges();
        expect(chatApi.getConversations.mock.calls.map(([params]) => params.binding)).toEqual([null]);
        expect(fixture.nativeElement.querySelector('.header-actions')).toBeNull();
    });

    it('pauses or resumes the route binding from its status menu and opens its settings, then reloads it', () => {
        permissions.can = () => true;
        try {
            listBindings([binding]);
            scopeTo('b-1');
            bindingActions.pause.mockReturnValue(of(true));
            pickRunState('Paused');
            expect(bindingActions.pause).toHaveBeenCalledWith(binding);

            const paused = { ...binding, is_active: false };
            listBindings([paused]);
            fixture.detectChanges();
            bindingActions.resume.mockReturnValue(of(true));
            const callsBefore = chatApi.getBindings.mock.calls.length;
            pickRunState('Live');
            expect(bindingActions.resume).toHaveBeenCalled();
            expect(chatApi.getBindings).toHaveBeenCalledTimes(callsBefore + 1);

            bindingActions.openSettings.mockReturnValue(of(undefined));
            headerButton('Settings')!.click();
            expect(bindingActions.openSettings).toHaveBeenCalledWith({ ...binding, is_active: false });
            expect(chatApi.getBindings).toHaveBeenCalledTimes(callsBefore + 2);
        } finally {
            permissions.can = (resource, action) =>
                resource === ResourceCode.Chats && (action === ActionCode.Use || action === ActionCode.Create);
        }
    });

    it("deletes the route binding from the toolbar's Delete desk after its confirmation, goes to All desks, then reloads the desks; a cancel stays", async () => {
        permissions.can = () => true;
        try {
            listBindings([binding]);
            scopeTo('b-1');
            const callsBefore = chatApi.getBindings.mock.calls.length;
            let finishNavigation: (navigated: boolean) => void = () => undefined;
            navigate.mockReturnValueOnce(new Promise<boolean>((resolve) => (finishNavigation = resolve)));
            bindingActions.delete.mockReturnValueOnce(of(true));

            headerButton('Delete desk')!.click();
            expect(bindingActions.delete).toHaveBeenCalledWith(binding);
            expect(navigate).toHaveBeenCalledWith(['/chat-bindings', 'all']);
            // The delete does not reload before the page has left.
            expect(chatApi.getBindings).toHaveBeenCalledTimes(callsBefore);
            finishNavigation(true);
            await vi.waitFor(() => expect(chatApi.getBindings).toHaveBeenCalledTimes(callsBefore + 1));
            expect(TestBed.inject(ToastService).error).not.toHaveBeenCalled();

            navigate.mockClear();
            bindingActions.delete.mockReturnValueOnce(of());
            headerButton('Delete desk')!.click();
            expect(navigate).not.toHaveBeenCalled();
        } finally {
            permissions.can = (resource, action) =>
                resource === ResourceCode.Chats && (action === ActionCode.Use || action === ActionCode.Create);
        }
    });

    it('offers Delete desk in the toolbar only with chats:delete', () => {
        permissions.can = (resource, action) => resource === ResourceCode.Chats && action !== ActionCode.Delete;
        try {
            listBindings([binding]);
            scopeTo('b-1');
            expect(headerButton('Delete desk')).toBeUndefined();
            expect(headerButton('Settings')).toBeDefined();
        } finally {
            permissions.can = (resource, action) =>
                resource === ResourceCode.Chats && (action === ActionCode.Use || action === ActionCode.Create);
        }
    });

    it('only reloads the desks when the route moved to another desk before the delete finished', () => {
        permissions.can = () => true;
        try {
            listBindings([binding, { ...binding, id: 'b-2', name: 'Sales' }]);
            scopeTo('b-1');
            const deleted$ = new Subject<boolean>();
            bindingActions.delete.mockReturnValueOnce(deleted$);
            headerButton('Delete desk')!.click();
            scopeTo('b-2');
            const callsBefore = chatApi.getBindings.mock.calls.length;

            deleted$.next(true);
            expect(navigate).not.toHaveBeenCalled();
            expect(chatApi.getBindings).toHaveBeenCalledTimes(callsBefore + 1);
        } finally {
            permissions.can = (resource, action) =>
                resource === ResourceCode.Chats && (action === ActionCode.Use || action === ActionCode.Create);
        }
    });

    describe('my name on the desk', () => {
        it('keeps the name visitors saw on a streamed operator message, and on a later copy without it', () => {
            fixture.componentInstance.selectConversation(row({ id: 'c-1' }));
            fixture.detectChanges();
            const streamed = {
                conversation_id: 'c-1',
                id: 'm-1',
                role: 'operator' as const,
                content: 'on my way',
                actions: null,
                action: null,
                created_at: '2026-10-10T10:01:00Z',
                author_user_id: 7,
                author_name: 'Bea Agent',
                visible_name: 'Mike',
            };
            messageCreated$.next(streamed);
            messageCreated$.next({ ...streamed, visible_name: null });
            fixture.detectChanges();
            expect(text('.message__author')).toEqual(['Bea Agent · as Mike']);
        });
    });

    it('sends a binding the route moves to and the server does not list back to All desks', () => {
        serverBindings = [binding];
        scopeTo('b-1');
        expect(navigate).not.toHaveBeenCalled();
        expect(text('.desk-toolbar__title')).toEqual(['Support']);

        scopeTo('gone');
        expect(navigate).toHaveBeenCalledWith(['/chat-bindings', 'all']);
        expect(TestBed.inject(ToastService).error).toHaveBeenCalled();
    });

    it('asks for a fresh list once for a desk the list lacks, and stays when that list has it', () => {
        listBindings([binding]);
        const callsBefore = chatApi.getBindings.mock.calls.length;
        serverBindings = [binding, { ...binding, id: 'b-9', name: 'Created elsewhere' }];
        scopeTo('b-9');
        expect(chatApi.getBindings).toHaveBeenCalledTimes(callsBefore + 1);
        expect(text('.desk-toolbar__title')).toEqual(['Created elsewhere']);
        expect(navigate).not.toHaveBeenCalled();
    });

    it('waits for a desk list already loading before it decides anything about the route desk', () => {
        const pending$ = new Subject<ChatBinding[]>();
        chatApi.getBindings.mockReturnValueOnce(pending$);
        // The desks shell's first load, still in flight when the page opens on a desk.
        TestBed.inject(ChatDesksStorageService).reload();
        scopeTo('b-2');
        expect(chatApi.getBindings).toHaveBeenCalledTimes(1);

        pending$.next([binding, { ...binding, id: 'b-2', name: 'Sales' }]);
        fixture.detectChanges();
        expect(text('.desk-toolbar__title')).toEqual(['Sales']);
        expect(chatApi.getBindings).toHaveBeenCalledTimes(1);
        expect(navigate).not.toHaveBeenCalled();
    });

    it('sends no desk request on a logout from a desk page, and neither warns nor leaves', () => {
        listBindings([binding]);
        scopeTo('b-1');
        const desksStorage = TestBed.inject(ChatDesksStorageService);
        const callsBefore = chatApi.getBindings.mock.calls.length;

        // What a logout does before its request returns: every storage cleared, the active org gone.
        desksStorage.clear();
        TestBed.inject(ActiveOrgService).set(null);
        fixture.detectChanges();

        expect(chatApi.getBindings).toHaveBeenCalledTimes(callsBefore);
        expect(navigate).not.toHaveBeenCalled();
        expect(TestBed.inject(ToastService).error).not.toHaveBeenCalled();
    });

    it('goes back to All desks without a message when the org changes on a binding page', () => {
        const activeOrg = TestBed.inject(ActiveOrgService);
        const previousOrg = activeOrg.activeOrgId();
        serverBindings = [binding];
        scopeTo('b-1');
        try {
            // As an org switch does: the storages are cleared, the org changes, the desks shell reloads the desks.
            const desksStorage = TestBed.inject(ChatDesksStorageService);
            desksStorage.clear();
            activeOrg.set((previousOrg ?? 0) + 1);
            // The new org's list does not have the binding.
            serverBindings = [];
            desksStorage.reload();
            fixture.detectChanges();
            expect(navigate).toHaveBeenCalledWith(['/chat-bindings', 'all']);
            expect(TestBed.inject(ToastService).error).not.toHaveBeenCalled();
        } finally {
            activeOrg.set(previousOrg);
        }
    });

    it('closes the open conversation when the route moves to another binding, not before', () => {
        fixture.componentInstance.selectConversation(row({ id: 'c-1' }));
        fixture.detectChanges();
        expect(fixture.nativeElement.querySelector('app-chat-thread')).not.toBeNull();

        scopeTo('b-2');
        expect(fixture.nativeElement.querySelector('app-chat-thread')).toBeNull();
    });

    it('appends a streamed message to the open thread once', () => {
        fixture.componentInstance.selectConversation(row({ id: 'c-1' }));
        fixture.detectChanges();
        const event: ChatInboxMessageEvent = {
            conversation_id: 'c-1',
            id: 'm-1',
            role: 'assistant',
            content: 'reply',
            actions: null,
            action: null,
            created_at: '2026-10-10T10:01:00Z',
            author_user_id: null,
            author_name: null,
            visible_name: null,
        };
        messageCreated$.next(event);
        messageCreated$.next(event);
        messageCreated$.next({ ...event, id: 'm-2', conversation_id: 'other' });
        fixture.detectChanges();
        expect(text('.message__content')).toEqual(['reply']);
    });

    it.each([
        { conversationKind: 'a live', isTest: false, rawDataCount: 0 },
        { conversationKind: 'a test', isTest: true, rawDataCount: 2 },
    ])(
        'keeps streamed action replies in $conversationKind conversation, raw data only for a test one',
        ({ isTest, rawDataCount }) => {
            // The page shows the list's row over the selected one, so the list must know it too.
            conversationUpdated$.next(row({ id: 'c-1', is_test: isTest }));
            fixture.componentInstance.selectConversation(row({ id: 'c-1', is_test: isTest }));
            fixture.detectChanges();
            const event: ChatInboxMessageEvent = {
                conversation_id: 'c-1',
                id: 'm-1',
                role: 'user',
                content: '',
                actions: null,
                action: { type: 'button', label: '<b>Yes</b>' },
                created_at: '2026-10-10T10:01:00Z',
                author_user_id: null,
                author_name: null,
                visible_name: null,
            };
            messageCreated$.next(event);
            messageCreated$.next({
                ...event,
                id: 'm-2',
                content: '<i>why</i>',
                action: { id: 'more' },
                created_at: '2026-10-10T10:02:00Z',
            });
            fixture.detectChanges();

            expect(text('.message__content')).toEqual(['<i>why</i>']);
            expect(text('.message__actions button')).toEqual(Array(rawDataCount).fill('Raw data'));
            expect(fixture.nativeElement.querySelector('.message b, .message i')).toBeNull();
        }
    );

    describe('older messages', () => {
        const thread = (count: number, prefix = 'm'): ChatOperatorMessage[] =>
            Array.from({ length: count }, (_, index) => ({
                id: `${prefix}-${index}`,
                role: 'user' as const,
                content: `${prefix} ${index}`,
                actions: null,
                action: null,
                session_id: null,
                // Older pages come an hour earlier.
                created_at: `2026-10-10T${{ older: '08', old: '09' }[prefix] ?? '10'}:${String(index).padStart(2, '0')}:00Z`,
                author_user_id: null,
                author_name: null,
                visible_name: null,
            }));
        const scroller = (): HTMLElement => fixture.nativeElement.querySelector('.thread');

        function openFullThread(id = 'c-1'): void {
            chatApi.getMessages.mockReturnValueOnce(of(thread(CHAT_MESSAGES_PAGE_SIZE)));
            fixture.componentInstance.selectConversation(row({ id }));
            fixture.detectChanges();
        }

        // Scrolled up from the bottom of the column-reverse thread.
        function userScrolls(): void {
            scroller().scrollTop = -40;
            scroller().dispatchEvent(new Event('scroll'));
        }

        it('does not page by itself on the first render, only once the user scrolled the thread', () => {
            openFullThread();
            chatApi.getMessages.mockClear();
            IntersectionObserverStub.current().intersect();
            expect(chatApi.getMessages).not.toHaveBeenCalled();

            chatApi.getMessages.mockReturnValueOnce(of([]));
            userScrolls();
            IntersectionObserverStub.current().intersect();
            expect(chatApi.getMessages).toHaveBeenCalledTimes(1);
            expect(chatApi.getMessages).toHaveBeenCalledWith('c-1', 'm-0');
        });

        it('sends one request while a page is loading, then prepends the page', () => {
            openFullThread();
            chatApi.getMessages.mockClear();
            const page$ = new Subject<ChatOperatorMessage[]>();
            chatApi.getMessages.mockReturnValueOnce(page$);
            userScrolls();
            IntersectionObserverStub.current().intersect();
            fixture.detectChanges();
            IntersectionObserverStub.current().intersect();
            expect(chatApi.getMessages).toHaveBeenCalledTimes(1);
            page$.next(thread(3, 'old'));
            page$.complete();
            fixture.detectChanges();
            expect(text('.message__content').slice(0, 3)).toEqual(['old 0', 'old 1', 'old 2']);
        });

        it('keeps loading while a landed page leaves the sentinel in view, and stops at the first page', () => {
            const box = (top: number, bottom: number) => ({ top, bottom }) as DOMRect;
            openFullThread();
            vi.spyOn(scroller(), 'getBoundingClientRect').mockReturnValue(box(0, 500));
            const sentinel = fixture.nativeElement.querySelector('.thread__older') as HTMLElement;
            vi.spyOn(sentinel, 'getBoundingClientRect').mockReturnValue(box(0, 30));
            chatApi.getMessages.mockClear();
            chatApi.getMessages
                .mockReturnValueOnce(of(thread(CHAT_MESSAGES_PAGE_SIZE, 'old')))
                .mockReturnValueOnce(of(thread(3, 'older')));
            userScrolls();
            IntersectionObserverStub.current().intersect();
            // Runs the after-render check the landed page scheduled.
            TestBed.inject(NgZone).run(() => TestBed.tick());

            expect(chatApi.getMessages.mock.calls.map((call) => (call as unknown[])[1])).toEqual(['m-0', 'old-0']);
            expect(fixture.nativeElement.querySelector('.thread__older')).toBeNull();
        });

        it('does not chain a load when the landed page pushed the sentinel out of view', () => {
            const box = (top: number, bottom: number) => ({ top, bottom }) as DOMRect;
            openFullThread();
            vi.spyOn(scroller(), 'getBoundingClientRect').mockReturnValue(box(0, 500));
            const sentinel = fixture.nativeElement.querySelector('.thread__older') as HTMLElement;
            vi.spyOn(sentinel, 'getBoundingClientRect').mockReturnValue(box(-900, -870));
            chatApi.getMessages.mockClear();
            chatApi.getMessages.mockReturnValueOnce(of(thread(CHAT_MESSAGES_PAGE_SIZE, 'old')));
            userScrolls();
            IntersectionObserverStub.current().intersect();
            // Runs the after-render check the landed page scheduled.
            TestBed.inject(NgZone).run(() => TestBed.tick());
            expect(chatApi.getMessages).toHaveBeenCalledTimes(1);
        });

        it('does not count a scroll event at the bottom (a browser clamp) as the user scrolling', () => {
            openFullThread();
            chatApi.getMessages.mockClear();
            scroller().scrollTop = 0;
            scroller().dispatchEvent(new Event('scroll'));
            IntersectionObserverStub.current().intersect();
            expect(chatApi.getMessages).not.toHaveBeenCalled();
        });

        it('drops an older page still loading when another conversation opens, which can page at once', () => {
            conversationUpdated$.next(row({ id: 'c-2', last_message_preview: 'second' }));
            openFullThread();
            const stale$ = new Subject<ChatOperatorMessage[]>();
            chatApi.getMessages.mockReturnValueOnce(stale$);
            userScrolls();
            IntersectionObserverStub.current().intersect();
            expect(stale$.observed).toBe(true);

            openFullThread('c-2');
            expect(stale$.observed).toBe(false);
            expect(text('.thread__older button')).toEqual(['Load older messages']);
            chatApi.getMessages.mockClear();
            chatApi.getMessages.mockReturnValueOnce(of([]));
            (fixture.nativeElement.querySelector('.thread__older button') as HTMLButtonElement).click();
            expect(chatApi.getMessages).toHaveBeenCalledWith('c-2', 'm-0');
        });

        it('never prepends a page requested before switching away and back (A → B → A)', () => {
            conversationUpdated$.next(row({ id: 'c-2', last_message_preview: 'second' }));
            openFullThread();
            const stale$ = new Subject<ChatOperatorMessage[]>();
            chatApi.getMessages.mockReturnValueOnce(stale$);
            userScrolls();
            IntersectionObserverStub.current().intersect();
            openFullThread('c-2');
            openFullThread('c-1');
            stale$.next(thread(3, 'old'));
            stale$.complete();
            fixture.detectChanges();
            expect(text('.message__content').filter((content) => content.startsWith('old '))).toEqual([]);
        });

        it('stops chaining when a landed page added nothing older', () => {
            const box = (top: number, bottom: number) => ({ top, bottom }) as DOMRect;
            openFullThread();
            vi.spyOn(scroller(), 'getBoundingClientRect').mockReturnValue(box(0, 500));
            const sentinel = fixture.nativeElement.querySelector('.thread__older') as HTMLElement;
            vi.spyOn(sentinel, 'getBoundingClientRect').mockReturnValue(box(0, 30));
            chatApi.getMessages.mockClear();
            // A full page of messages already listed: the oldest stays the same.
            chatApi.getMessages.mockReturnValueOnce(of(thread(CHAT_MESSAGES_PAGE_SIZE)));
            userScrolls();
            IntersectionObserverStub.current().intersect();
            TestBed.inject(NgZone).run(() => TestBed.tick());
            expect(chatApi.getMessages).toHaveBeenCalledTimes(1);
        });

        describe('after a reconnect', () => {
            // Written an hour after the open thread's messages.
            const newer = (count: number): ChatOperatorMessage[] =>
                thread(count, 'new').map((message) => ({
                    ...message,
                    created_at: message.created_at.replace('T10:', 'T11:'),
                }));
            const olderButton = (): HTMLButtonElement =>
                fixture.nativeElement.querySelector('.thread__older button') as HTMLButtonElement;

            function reconnectWith(newestPage: ChatOperatorMessage[]): void {
                chatApi.getMessages.mockReturnValueOnce(of(newestPage));
                readyEpoch.update((value) => value + 1);
                fixture.detectChanges();
            }

            it('merges a newest page that overlaps the thread', () => {
                openFullThread();
                reconnectWith([...thread(CHAT_MESSAGES_PAGE_SIZE).slice(10), ...newer(10)]);
                const shown = text('.message__content');
                expect(shown).toHaveLength(CHAT_MESSAGES_PAGE_SIZE + 10);
                expect([shown[0], shown.at(-1)]).toEqual(['m 0', 'new 9']);
            });

            it('shows the newest page alone when more than a page arrived meanwhile, and pages back from it', () => {
                openFullThread();
                reconnectWith(newer(CHAT_MESSAGES_PAGE_SIZE));
                const shown = text('.message__content');
                expect(shown).toHaveLength(CHAT_MESSAGES_PAGE_SIZE);
                expect([shown[0], shown.at(-1)]).toEqual(['new 0', 'new 49']);

                chatApi.getMessages.mockClear();
                chatApi.getMessages.mockReturnValueOnce(of([]));
                olderButton().click();
                expect(chatApi.getMessages).toHaveBeenCalledWith('c-1', 'new-0');
            });

            it('drops an older page still loading when the newest page replaces the thread', () => {
                openFullThread();
                const stale$ = new Subject<ChatOperatorMessage[]>();
                chatApi.getMessages.mockReturnValueOnce(stale$);
                olderButton().click();
                expect(stale$.observed).toBe(true);

                reconnectWith(newer(CHAT_MESSAGES_PAGE_SIZE));
                expect(stale$.observed).toBe(false);
                expect(text('.thread__older button')).toEqual(['Load older messages']);
            });
        });

        it('starts over on another conversation: no paging until the user scrolls that thread', () => {
            conversationUpdated$.next(row({ id: 'c-2', last_message_preview: 'second' }));
            openFullThread();
            userScrolls();
            openFullThread('c-2');
            chatApi.getMessages.mockClear();
            IntersectionObserverStub.current().intersect();
            expect(chatApi.getMessages).not.toHaveBeenCalled();
        });
    });

    it('keeps the selection and the thread while a reconnect reload is in flight, then merges both', () => {
        const component = fixture.componentInstance;
        const first: ChatOperatorMessage = {
            id: 'm-1',
            role: 'user',
            content: 'first',
            actions: null,
            action: null,
            session_id: null,
            created_at: '2026-10-10T10:00:00Z',
            author_user_id: null,
            author_name: null,
            visible_name: null,
        };
        const second: ChatOperatorMessage = {
            ...first,
            id: 'm-2',
            role: 'assistant',
            content: 'second',
            created_at: '2026-10-10T10:01:00Z',
        };
        const third: ChatOperatorMessage = {
            ...second,
            id: 'm-3',
            content: 'third',
            created_at: '2026-10-10T10:02:00Z',
        };
        chatApi.getMessages.mockReturnValueOnce(of([first, second]));
        component.selectConversation(row({ id: 'c-1' }));
        fixture.detectChanges();
        expect(text('.message__content')).toEqual(['first', 'second']);

        const page$ = new Subject<ChatConversationPage>();
        const thread$ = new Subject<ChatOperatorMessage[]>();
        chatApi.getMessages.mockReturnValueOnce(thread$);
        // Opened from outside the column, the conversation brought its section, Bot, into it.
        reloadWith({ bot: page$ });
        expect(component.selectedId()).toBe('c-1');
        expect(text('.message__content')).toEqual(['first', 'second']);
        expect(text('.conversation-row__preview')).toEqual(['hello']);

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
        thread$.next([second, third]);
        fixture.detectChanges();
        expect(text('.conversation-row__preview')).toEqual(['live', 'fresh']);
        expect(component.selectedId()).toBe('c-1');
        // No longer listed: the thread keeps the row it held.
        expect(component.selected()?.id).toBe('c-1');
        expect(text('.message__content')).toEqual(['first', 'second', 'third']);
    });

    it('takes the refetched row after a reconnect reload: a new holder reaches the header and the composer', () => {
        const component = fixture.componentInstance;
        const mine = handedOff('c-1', '2026-10-10T09:00:00Z', { mode: 'human', assigned_operator_id: 3 });
        listBindings([binding]);
        reloadWith({ waiting: page([mine]) });
        component.selectConversation(mine);
        fixture.detectChanges();
        expect(composerInput().disabled).toBe(false);

        // The stream dropped meanwhile, and another operator took the conversation with force: no event reached us.
        reloadWith({ waiting: page([{ ...mine, assigned_operator_id: 7 }]) });

        // Not held any more: the call to take it over stands in place of the field.
        expect(fixture.nativeElement.querySelector('.composer textarea')).toBeNull();
        // Another operator's now: the header offers taking it over.
        expect(openThreadMenu()).toContain('Take over');
    });

    it('shows a started test conversation in the header even when its stream event came first, and follows its state', () => {
        const created = row({ id: 'c-9', is_test: true, last_message_at: null, last_message_preview: '' });
        chatApi.createTestConversation.mockReturnValue(
            defer(() => {
                conversationUpdated$.next(created);
                return of({ visitor_token: 'vt-9', conversation: created });
            })
        );
        listBindings([binding]);
        scopeTo('b-1');

        newTestChat()!.click();
        fixture.detectChanges();
        expect(text('.thread-header__visitor')).toEqual(['Visitor 1']);

        // It has no messages yet, and stays the open one as it changes.
        conversationUpdated$.next({ ...created, state: 'processing' });
        fixture.detectChanges();
        expect(text('.thread-header__visitor')).toEqual(['Visitor 1']);
        expect(text('.thread__replying')).toEqual(['Bot is replying...']);
    });

    it('enables the composer from the claim response without waiting for a stream event', () => {
        chatApi.claim.mockReturnValue(of(row({ id: 'c-1', mode: 'human', assigned_operator_id: 3 })));
        fixture.componentInstance.selectConversation(row({ id: 'c-1' }));
        fixture.detectChanges();
        expect(composerInput()).toBeNull();

        (fixture.nativeElement.querySelector('.composer__take-over-button') as HTMLButtonElement).click();
        fixture.detectChanges();
        expect(chatApi.claim).toHaveBeenCalledWith('c-1');
        expect(composerInput().disabled).toBe(false);
    });

    describe('visitor token of an older test conversation', () => {
        const visitorButton = (): HTMLButtonElement =>
            fixture.nativeElement.querySelectorAll('.composer__roles .composer__role')[0];

        function selectTest(id: string): void {
            conversationUpdated$.next(row({ id, is_test: true }));
            fixture.componentInstance.selectConversation(row({ id, is_test: true }));
            fixture.detectChanges();
        }

        it('fetches one token when it is selected and enables Visitor', () => {
            const token$ = new Subject<{ visitor_token: string }>();
            chatApi.issueVisitorToken.mockReturnValueOnce(token$);
            selectTest('t-1');
            expect(visitorButton().disabled).toBe(true);

            // A stream update of the same conversation while the request is in flight sends no second one.
            conversationUpdated$.next(row({ id: 't-1', is_test: true, last_message_preview: 'again' }));
            fixture.detectChanges();
            expect(chatApi.issueVisitorToken).toHaveBeenCalledTimes(1);
            expect(chatApi.issueVisitorToken).toHaveBeenCalledWith('t-1');

            token$.next({ visitor_token: 'vt-1' });
            token$.complete();
            fixture.detectChanges();
            expect(visitorButton().disabled).toBe(false);
            expect(visitorButton().getAttribute('aria-pressed')).toBe('true');
        });

        it('keeps Visitor disabled when the token is refused, and retries when selected again', () => {
            chatApi.issueVisitorToken.mockReturnValueOnce(throwError(() => new HttpErrorResponse({ status: 500 })));
            selectTest('t-1');
            expect(visitorButton().disabled).toBe(true);

            chatApi.issueVisitorToken.mockReturnValueOnce(of({ visitor_token: 'vt-2' }));
            fixture.componentInstance.selectConversation(row({ id: 't-1', is_test: true }));
            fixture.detectChanges();
            expect(chatApi.issueVisitorToken).toHaveBeenCalledTimes(2);
            expect(visitorButton().disabled).toBe(false);
        });

        it('stores a token that arrives after switching away without changing the open composer, and reuses it', () => {
            const token$ = new Subject<{ visitor_token: string }>();
            chatApi.issueVisitorToken.mockReturnValueOnce(token$);
            selectTest('t-1');
            fixture.componentInstance.selectConversation(row({ id: 'c-1' }));
            fixture.detectChanges();
            token$.next({ visitor_token: 'vt-late' });
            token$.complete();
            fixture.detectChanges();
            // The open conversation is a real one: still no visitor switch.
            expect(fixture.nativeElement.querySelector('.composer__roles')).toBeNull();

            fixture.componentInstance.selectConversation(row({ id: 't-1', is_test: true }));
            fixture.detectChanges();
            expect(chatApi.issueVisitorToken).toHaveBeenCalledTimes(1);
            expect(visitorButton().disabled).toBe(false);
        });
    });

    describe('action buttons of bot messages', () => {
        const message = (overrides: Partial<ChatOperatorMessage>): ChatOperatorMessage => ({
            id: 'm-1',
            role: 'assistant',
            content: 'How can I help?',
            actions: null,
            action: null,
            session_id: null,
            created_at: '2026-10-10T10:01:00Z',
            author_user_id: null,
            author_name: null,
            visible_name: null,
            ...overrides,
        });
        const askOrder = { type: 'prompt', text: 'Where is my order?' };
        const talkToPerson = {
            type: 'button',
            action: 'sendAction',
            text: 'Talk to a person',
            params: { id: 'request_human' },
        };
        const trackParcel = {
            type: 'link',
            text: 'Track the parcel',
            params: { url: 'https://track.example/EP104320001' },
        };

        /** Opens `conversation` with these messages; a token, when given, answers the visitor token request. */
        function open(conversation: ChatConversation, messages: ChatOperatorMessage[], token: string | null): void {
            if (token) chatApi.issueVisitorToken.mockReturnValueOnce(of({ visitor_token: token }));
            chatApi.getMessages.mockReturnValueOnce(of(messages));
            conversationUpdated$.next(conversation);
            fixture.componentInstance.selectConversation(conversation);
            fixture.detectChanges();
        }

        const controls = (): HTMLElement[] =>
            Array.from(
                (fixture.nativeElement as HTMLElement).querySelectorAll<HTMLElement>(
                    '[data-test="chat-message-actions"] button, [data-test="chat-message-actions"] a'
                )
            );
        const control = (label: string): HTMLElement | undefined =>
            controls().find((element) => element.textContent?.replace(/\s+/g, ' ').trim() === label);

        /** 'link': an active link; 'enabled' / 'disabled': a button; 'missing': no control with that text. */
        function stateOf(label: string): 'link' | 'enabled' | 'disabled' | 'missing' | 'other' {
            const element = control(label);
            if (!element) return 'missing';
            if (element instanceof HTMLAnchorElement && element.hasAttribute('href')) return 'link';
            if (element instanceof HTMLButtonElement) return element.disabled ? 'disabled' : 'enabled';
            return 'other';
        }

        const testChat = row({ id: 't-1', is_test: true });

        it('shows buttons by sequence, then links, then prompts, none for a form or a date picker, and keeps Raw data', () => {
            open(
                testChat,
                [
                    message({
                        actions: [
                            askOrder,
                            trackParcel,
                            // A button the widget does not answer with a message: shown, but it sends nothing here.
                            // Rows go by sequence as numbers, 2 before 10; a button without one counts as 1.
                            { type: 'button', action: 'openFlow', text: 'Open flow', sequence: 10 },
                            talkToPerson,
                            { type: 'button', action: 'sendAction', text: 'Show my orders', sequence: 2 },
                            { type: 'form', text: 'Your details', fields: [{ name: 'email' }] },
                            { type: 'datetimePicker', text: 'Pick a delivery slot' },
                        ],
                    }),
                ],
                'vt-1'
            );

            expect(text('[data-test="chat-message"][data-role="assistant"] button')).toContain('Raw data');
            expect(controls().map((element) => element.textContent?.replace(/\s+/g, ' ').trim())).toEqual([
                'Talk to a person',
                'Show my orders',
                'Open flow',
                'Track the parcel',
                'Where is my order?',
            ]);
            expect([stateOf('Where is my order?'), stateOf('Open flow')]).toEqual(['enabled', 'disabled']);
        });

        // `style` is the bot's alone: what the button sends back carries only its type, action, text and params.
        const styledTalkToPerson = { ...talkToPerson, style: 'primary' };

        it.each([
            // The action as the bot sent it, not as the button sends it back.
            {
                case: 'an enabled button of a test chat',
                conversation: testChat,
                token: 'vt-1',
                action: styledTalkToPerson,
                shows: ['"style"'],
                hides: [],
            },
            // Disabled: the action, then why, after a blank line.
            {
                case: 'a disabled button of a test chat',
                conversation: testChat,
                token: 'vt-1',
                action: { type: 'button', action: 'openFlow', text: 'Open flow' },
                shows: ['"openFlow"', /\n\n\S/],
                hides: [],
            },
            // Disabled here too: its tooltip still says why, only without the action.
            {
                case: 'a live website chat',
                conversation: row({ id: 'c-1' }),
                token: null,
                action: styledTalkToPerson,
                shows: [/\S/],
                hides: ['"style"'],
            },
        ])("shows the action's JSON in a control's tooltip on a test chat, never on a live one ($case)", (testCase) => {
            open(testCase.conversation, [message({ actions: [testCase.action] })], testCase.token);

            const tooltip = fixture.debugElement
                .queryAll(By.directive(MatTooltip))
                .find((host) => host.nativeElement.textContent.replace(/\s+/g, ' ').trim() === testCase.action.text)!
                .injector.get(MatTooltip).message;
            for (const part of testCase.shows) expect(tooltip).toMatch(part);
            for (const part of testCase.hides) expect(tooltip).not.toMatch(part);
        });

        it.each([
            { case: 'a prompt', action: askOrder, extras: {} },
            {
                case: 'a sendAction button with params',
                action: talkToPerson,
                extras: {
                    action: {
                        type: 'button',
                        action: 'sendAction',
                        text: 'Talk to a person',
                        params: { id: 'request_human' },
                    },
                },
            },
            {
                case: 'a sendButtonTextWithParams button with empty params',
                action: { type: 'button', action: 'sendButtonTextWithParams', text: 'Show my orders', params: {} },
                extras: { action: { type: 'button', action: 'sendButtonTextWithParams', text: 'Show my orders' } },
            },
        ])('sends what the widget sends, as the visitor, for $case', ({ action, extras }) => {
            chatApi.sendAsVisitor.mockReturnValueOnce(of({ message_id: 'm-9', state: 'processing' }));
            open(testChat, [message({ actions: [action] })], 'vt-1');
            expect(stateOf(action.text)).toBe('enabled');

            control(action.text)!.click();
            fixture.detectChanges();

            expect(chatApi.sendAsVisitor.mock.calls).toStrictEqual([['t-1', 'vt-1', action.text, extras]]);
        });

        it('sends a clicked prompt as the visitor whichever role the composer is on, and leaves the draft alone', () => {
            // Forwarded to an operator: no run starts, so the prompt can be clicked again straight away.
            const forwarded = () => of({ message_id: 'm-9', state: 'forwarded_to_operator' });
            const refused = () =>
                throwError(
                    () =>
                        new HttpErrorResponse({
                            status: 400,
                            error: {
                                type: 'validation_error',
                                errors: [{ code: 'invalid', detail: 'Unknown action', attr: 'action' }],
                            },
                        })
                );
            const sent = ['t-1', 'vt-1', 'Where is my order?', {}];
            open(testChat, [message({ actions: [askOrder] })], 'vt-1');

            typeInComposer('My order number is');
            chatApi.sendAsVisitor.mockReturnValueOnce(forwarded());
            control('Where is my order?')!.click();
            fixture.detectChanges();
            expect(chatApi.sendAsVisitor.mock.calls).toStrictEqual([sent]);
            expect(composerInput().value).toBe('My order number is');

            // A refused click puts nothing into the field; the server's reason is shown above it.
            typeInComposer('');
            chatApi.sendAsVisitor.mockReturnValueOnce(refused());
            control('Where is my order?')!.click();
            fixture.detectChanges();
            expect(chatApi.sendAsVisitor.mock.calls).toStrictEqual([sent, sent]);
            expect(composerInput().value).toBe('');
            expect(text('.composer__notice')).toEqual(['Unknown action']);

            (
                fixture.nativeElement.querySelectorAll('.composer__roles .composer__role')[1] as HTMLButtonElement
            ).click();
            fixture.detectChanges();
            chatApi.sendAsVisitor.mockReturnValueOnce(forwarded());
            control('Where is my order?')!.click();
            fixture.detectChanges();
            expect(chatApi.sendAsVisitor.mock.calls).toStrictEqual([sent, sent, sent]);
        });

        it.each([
            { case: 'in params.url', link: { params: { url: 'https://track.example/EP104320001' } } },
            { case: 'in url only', link: { url: 'https://track.example/EP104320001' } },
            {
                case: 'in url, params.url being empty',
                link: { params: { url: '' }, url: 'https://track.example/EP104320001' },
            },
            // What opens is the URL as parsed, not the text as written.
            { case: 'written without slashes', link: { params: { url: 'https:track.example/EP104320001' } } },
        ])('opens a link to its http(s) URL $case in a new tab', ({ link }) => {
            open(testChat, [message({ actions: [{ type: 'link', text: 'Track the parcel', ...link }] })], 'vt-1');

            const anchor = control('Track the parcel') as HTMLAnchorElement;
            expect(anchor.tagName).toBe('A');
            expect(anchor.getAttribute('href')).toBe('https://track.example/EP104320001');
            expect(anchor.getAttribute('target')).toBe('_blank');
            expect(anchor.getAttribute('rel')).toContain('noopener');
        });

        it('opens nothing for a link to a javascript: URL', () => {
            open(
                testChat,
                [
                    message({
                        actions: [{ type: 'link', text: 'Track the parcel', params: { url: 'javascript:alert(1)' } }],
                    }),
                ],
                'vt-1'
            );

            expect(stateOf('Track the parcel')).toBe('disabled');
        });

        it.each([
            // A system line after the latest bot reply leaves it the one to answer.
            {
                case: 'a system line',
                after: message({ id: 'm-s', role: 'system', content: 'Run finished' }),
                latestPrompt: 'enabled',
            },
            {
                case: 'an operator message',
                after: message({
                    id: 'm-o',
                    role: 'operator',
                    content: 'I will change it for you',
                    author_user_id: 3,
                    author_name: 'Ada Lovelace',
                }),
                latestPrompt: 'disabled',
            },
        ])(
            "disables a bot reply's prompts once someone wrote after it, but keeps its links ($case last)",
            ({ after, latestPrompt }) => {
                open(
                    testChat,
                    [
                        message({ id: 'm-a', actions: [askOrder, trackParcel], created_at: '2026-10-10T10:01:00Z' }),
                        message({ id: 'm-v', role: 'user', content: 'My parcel', created_at: '2026-10-10T10:02:00Z' }),
                        message({
                            id: 'm-b',
                            actions: [
                                { type: 'prompt', text: 'Change the address' },
                                { type: 'link', text: 'Delivery terms', url: 'https://shop.example/delivery' },
                            ],
                            created_at: '2026-10-10T10:03:00Z',
                        }),
                        { ...after, created_at: '2026-10-10T10:04:00Z' },
                    ],
                    'vt-1'
                );

                expect([
                    stateOf('Where is my order?'),
                    stateOf('Track the parcel'),
                    stateOf('Change the address'),
                    stateOf('Delivery terms'),
                ]).toEqual(['disabled', 'link', latestPrompt, 'link']);
            }
        );

        it('disables every action once an open test chat is closed', () => {
            const actions = [askOrder, talkToPerson, trackParcel];
            open(testChat, [message({ actions })], 'vt-1');
            expect([stateOf('Where is my order?'), stateOf('Talk to a person'), stateOf('Track the parcel')]).toEqual([
                'enabled',
                'enabled',
                'link',
            ]);

            conversationUpdated$.next(
                row({
                    id: 't-1',
                    is_test: true,
                    status: 'closed',
                    close_reason: 'resolved',
                    closed_at: '2026-10-10T10:05:00Z',
                    closed_by_user_id: 3,
                })
            );
            fixture.detectChanges();

            expect([stateOf('Where is my order?'), stateOf('Talk to a person'), stateOf('Track the parcel')]).toEqual([
                'disabled',
                'disabled',
                'disabled',
            ]);
        });

        it.each([
            { case: 'a live website chat', conversation: row({ id: 'c-1' }), token: null, link: 'disabled' },
            {
                case: 'a test chat an operator took',
                conversation: row({ id: 't-1', is_test: true, mode: 'human', assigned_operator_id: 3 }),
                token: 'vt-1',
                link: 'link',
            },
            {
                case: 'a test chat the bot is replying in',
                conversation: row({ id: 't-1', is_test: true, state: 'processing' }),
                token: 'vt-1',
                link: 'link',
            },
            // The visitor token request has not answered yet.
            { case: 'a test chat without its visitor token', conversation: testChat, token: null, link: 'link' },
        ])('disables the sending controls in $case', ({ conversation, token, link }) => {
            open(conversation, [message({ actions: [askOrder, talkToPerson, trackParcel] })], token);

            expect([stateOf('Where is my order?'), stateOf('Talk to a person'), stateOf('Track the parcel')]).toEqual([
                'disabled',
                'disabled',
                link,
            ]);
        });
    });

    describe('thread header', () => {
        const header = (): HTMLElement => fixture.nativeElement.querySelector('.thread-header');

        function open(conversation: ChatConversation): void {
            listBindings([binding]);
            conversationUpdated$.next(conversation);
            fixture.componentInstance.selectConversation(conversation);
            fixture.detectChanges();
        }

        it('hides the conversation actions without chats:use', () => {
            permissions.can = () => false;
            try {
                fixture = TestBed.createComponent(ChatPageComponent);
                fixture.detectChanges();
                open(handedOff('c-1', '2026-10-10T09:00:00Z', { mode: 'human', assigned_operator_id: 3 }));
                expect(header().querySelector('app-button')).toBeNull();
                // Copying the visitor's id changes nothing, so it stays.
                expect(openThreadMenu()).toEqual(['Copy Visitor ID']);
            } finally {
                permissions.can = (resource, action) =>
                    resource === ResourceCode.Chats && (action === ActionCode.Use || action === ActionCode.Create);
            }
        });
    });

    describe('the actions by desk style', () => {
        const ongoing: ChatBinding = { ...binding, style: 'ongoing' };
        const at = '2026-10-10T09:00:00Z';
        const mine = handedOff('c-1', at, { mode: 'human', assigned_operator_id: 3 });
        const others = handedOff('c-1', at, { mode: 'human', assigned_operator_id: 7 });
        const bots = row({ id: 'c-1' });
        const closed = row({
            id: 'c-1',
            mode: 'human',
            assigned_operator_id: 3,
            status: 'closed',
            close_reason: 'resolved',
            closed_at: at,
            closed_by_user_id: 3,
        });

        /** Opens `conversation` on a desk of `desk`'s style; null: its desk is not known. */
        function openOn(desk: ChatBinding | null, conversation: ChatConversation): void {
            listBindings(desk ? [desk] : []);
            conversationUpdated$.next(conversation);
            fixture.componentInstance.selectConversation(conversation);
            fixture.detectChanges();
        }

        const chooseInThreadMenu = (label: string): void => {
            (
                fixture.nativeElement.querySelector('.thread-header .chat-action-menu__trigger') as HTMLButtonElement
            ).click();
            fixture.detectChanges();
            Array.from(document.querySelectorAll<HTMLButtonElement>('.chat-action-menu__item'))
                .find((item) => item.textContent?.trim() === label)!
                .click();
            fixture.detectChanges();
        };

        // The table itself is `conversation-actions.util.spec.ts`; these prove the page feeds it.
        it.each([
            {
                case: 'mine on a Support desk',
                desk: binding,
                conversation: mine,
                primary: ['Resolve'],
                menu: ['Hand Back to Bot', 'Copy Visitor ID'],
            },
            {
                case: "another operator's on an Ongoing desk",
                desk: ongoing,
                conversation: others,
                primary: [],
                menu: ['Take over', 'Hand Back to Bot', 'Close conversation', 'Copy Visitor ID'],
            },
            {
                case: "the bot's on a desk not known",
                desk: null,
                conversation: bots,
                primary: [],
                menu: ['Copy Visitor ID'],
            },
            { case: 'a closed one', desk: binding, conversation: closed, primary: [], menu: ['Copy Visitor ID'] },
        ])(
            "feeds the desk's style, who holds it and whether it is closed into the actions: $case",
            ({ desk, conversation, primary, menu }) => {
                openOn(desk, conversation);
                expect(text('.thread-header app-button')).toEqual(primary);
                expect(openThreadMenu()).toEqual(menu);
            }
        );

        it('hands the conversation back to the bot with Done, and it stays open', () => {
            openOn(ongoing, mine);
            chatApi.release.mockReturnValue(of(row({ id: 'c-1' })));
            threadAction('Done')!.click();
            fixture.detectChanges();
            expect(chatApi.release).toHaveBeenCalledWith('c-1');
            expect(chatApi.close).not.toHaveBeenCalled();
            expect(fixture.nativeElement.querySelector('.thread-closed')).toBeNull();
        });

        it('asks before Close conversation from the ⋯ menu', () => {
            openOn(ongoing, mine);
            confirmation.confirm.mockReturnValue(of(true));
            chatApi.close.mockReturnValue(of(closed));
            chooseInThreadMenu('Close conversation');
            expect(confirmation.confirm).toHaveBeenCalledTimes(1);
            expect(chatApi.close).toHaveBeenCalledWith('c-1', false);
        });
    });

    describe('a closed conversation', () => {
        const at = '2026-10-10T09:00:00Z';
        const mine = handedOff('c-1', at, {
            mode: 'human',
            assigned_operator_id: 3,
            handoff_reason: 'Asked for a human',
        });
        const closedVersion = (overrides: Partial<ChatConversation> = {}): ChatConversation => ({
            ...mine,
            visitor_waiting_since: null,
            status: 'closed',
            close_reason: 'resolved',
            closed_at: new Date().toISOString(),
            closed_by_user_id: 3,
            ...overrides,
        });
        const banner = (): HTMLElement | null => fixture.nativeElement.querySelector('.thread-closed');

        function openMine(): void {
            listBindings([binding]);
            conversationUpdated$.next(mine);
            fixture.componentInstance.selectConversation(mine);
            fixture.detectChanges();
        }

        it('turns read-only as it closes: no composer, and no actions in the header', () => {
            openMine();
            expect(composerInput()).not.toBeNull();

            conversationUpdated$.next(closedVersion({ close_reason: 'ended', closed_by_user_id: null }));
            fixture.detectChanges();
            expect(fixture.nativeElement.querySelector('app-chat-thread-composer')).toBeNull();
            expect(fixture.nativeElement.querySelector('.thread-header app-button')).toBeNull();
            expect(openThreadMenu()).toEqual(['Copy Visitor ID']);
        });

        // The sync's own rules (first ready, newer live rows, desk changes) are `open-conversation-sync.service.spec.ts`.
        it('follows the server after a reconnect: one closed while the stream was down turns read-only', () => {
            openMine();
            expect(fixture.nativeElement.querySelector('app-chat-thread-composer')).not.toBeNull();
            chatApi.getConversation.mockReturnValueOnce(
                of(closedVersion({ close_reason: 'inactive', closed_by_user_id: null }))
            );

            // The close never reached the stream, and the reload lists the conversation in no open section.
            reloadWith({});

            expect(chatApi.getConversation).toHaveBeenCalledWith('c-1');
            expect(fixture.nativeElement.querySelector('app-chat-thread-composer')).toBeNull();
            expect(fixture.nativeElement.querySelector('.thread-header app-button')).toBeNull();
        });

        it('fetches no visitor token for a closed test conversation: it takes no more messages', () => {
            const closedTest = closedVersion({ id: 't-1', is_test: true });
            conversationUpdated$.next(closedTest);
            fixture.componentInstance.selectConversation(closedTest);
            fixture.detectChanges();
            expect(chatApi.issueVisitorToken).not.toHaveBeenCalled();
            expect(banner()).not.toBeNull();
        });
    });

    describe('on a phone', () => {
        const host = (): HTMLElement => fixture.nativeElement as HTMLElement;
        const menuItems = (): string[] =>
            Array.from(document.querySelectorAll<HTMLButtonElement>('.chat-action-menu__item')).map(
                (item) => item.textContent?.trim() ?? ''
            );
        function openMenu(scope: string): void {
            (host().querySelector(`${scope} .chat-action-menu__trigger`) as HTMLButtonElement).click();
            fixture.detectChanges();
        }

        /** A fresh page on desk b-1: permissions are read once, as the page is created. */
        function renderOnDesk(): void {
            fixture = TestBed.createComponent(ChatPageComponent);
            fixture.detectChanges();
            scopeTo('b-1');
        }

        beforeEach(() => {
            isPhone.set(true);
            listBindings([binding]);
            fixture.detectChanges();
        });

        it('offers the desk actions in its ⋯ menu by permission', () => {
            const permitted = permissions.can;
            try {
                permissions.can = () => true;
                renderOnDesk();
                openMenu('.phone-bar');
                expect(menuItems()).toEqual([
                    'Operator name',
                    'Settings',
                    'Copy install snippet',
                    'Pause',
                    'Delete desk',
                ]);
                closeMenu();

                permissions.can = (resource, action) => resource === ResourceCode.Chats && action !== ActionCode.Delete;
                renderOnDesk();
                openMenu('.phone-bar');
                expect(menuItems()).toEqual(['Operator name', 'Settings', 'Copy install snippet', 'Pause']);
                closeMenu();

                permissions.can = (_resource, action) => action === ActionCode.Read;
                renderOnDesk();
                // An operator's desk has nothing to change or connect: no ⋯ menu at all.
                expect(host().querySelector('.phone-bar app-chat-action-menu')).toBeNull();
            } finally {
                permissions.can = permitted;
            }
        });
    });
});
