import { signal, WritableSignal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { MatTooltip } from '@angular/material/tooltip';
import { By } from '@angular/platform-browser';

import { PhoneLayoutService } from '../../../../core/services/phone-layout.service';
import { PermissionsService } from '../../../../services/auth/permissions.service';
import { ProfileService } from '../../../../services/auth/profile.service';
import { ToastService } from '../../../../services/notifications';
import { ChatBinding, ChatConversation } from '../../models/chat.model';
import { ChatConversationActionsService } from '../../services/chat-conversation-actions.service';
import { OpenConversationService } from '../../services/open-conversation.service';
import { ChatThreadHeaderComponent } from './chat-thread-header.component';

class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

const MESSAGE_AT = '2026-10-12T14:24:00.000000Z';
const HANDOFF_AT = '2026-10-12T14:20:00.000000Z';

const SUPPORT_DESK: Partial<ChatBinding> = { name: 'Support desk', style: 'support' };

const conversation = (overrides: Partial<ChatConversation> = {}): ChatConversation => ({
    id: '3f2b8c1e-9a4d-4e7b-8c21-5d6f0a1b2c3d',
    binding_id: 'b-1',
    mode: 'bot',
    state: 'idle',
    is_test: false,
    assigned_operator_id: null,
    tokens_used: 0,
    turns: 0,
    tokens_today: 0,
    turns_today: 0,
    last_message_at: null,
    last_message_preview: '',
    handoff_reason: '',
    handoff_at: null,
    claimed_at: null,
    visitor_number: 12,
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

describe('ChatThreadHeaderComponent', () => {
    let fixture: ComponentFixture<ChatThreadHeaderComponent>;
    let writeText: ReturnType<typeof vi.fn>;

    function choose(label: string): void {
        (fixture.nativeElement as HTMLElement).querySelector<HTMLButtonElement>('.chat-action-menu__trigger')?.click();
        fixture.detectChanges();
        Array.from(document.querySelectorAll<HTMLButtonElement>('.chat-action-menu__item'))
            .find((item) => item.textContent?.trim() === label)
            ?.click();
        fixture.detectChanges();
    }

    beforeEach(() => {
        vi.useFakeTimers();
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        writeText = vi.fn(() => Promise.resolve());
        Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true });
        TestBed.configureTestingModule({
            imports: [ChatThreadHeaderComponent],
            providers: [
                { provide: PhoneLayoutService, useValue: { isPhone: signal(false) } },
                { provide: PermissionsService, useValue: { can: () => true } },
                { provide: ProfileService, useValue: { currentUserSignal: signal({ id: 3 }) } },
                { provide: ChatConversationActionsService, useValue: { isPending: signal(false), resolve: vi.fn() } },
                { provide: OpenConversationService, useValue: { close: vi.fn() } },
                { provide: ToastService, useValue: { success: vi.fn(), error: vi.fn() } },
            ],
        });
    });

    afterEach(() => {
        vi.useRealTimers();
        vi.unstubAllGlobals();
        Reflect.deleteProperty(navigator, 'clipboard');
    });

    it.each([
        { visitor: 'a signed visitor', overrides: { chat_user_id: 'customer-881' }, copied: 'customer-881' },
        { visitor: 'an anonymous visitor', overrides: {}, copied: '12' },
    ])('copies the id of $visitor', async ({ overrides, copied }) => {
        fixture = TestBed.createComponent(ChatThreadHeaderComponent);
        fixture.componentRef.setInput('binding', SUPPORT_DESK);
        fixture.componentRef.setInput('conversation', conversation(overrides));
        fixture.detectChanges();

        choose('Copy Visitor ID');
        await vi.advanceTimersByTimeAsync(0);

        expect(writeText).toHaveBeenCalledWith(copied);
    });

    it.each([
        {
            case: 'taken by an operator',
            overrides: {
                mode: 'human',
                handoff_at: HANDOFF_AT,
                assigned_operator_id: 7,
                assigned_operator_name: 'Mike',
                last_message_at: MESSAGE_AT,
            },
            name: 'In progress',
            note: 'Taken by Mike',
            tabindex: '0',
        },
        // Nothing to say in a tooltip, so nothing to focus.
        { case: 'held by nobody', overrides: { last_message_at: MESSAGE_AT }, name: 'Bot', note: '', tabindex: null },
    ] as const)(
        'announces the section of a conversation $case on the avatar',
        ({ overrides, name, note, tabindex }) => {
            fixture = TestBed.createComponent(ChatThreadHeaderComponent);
            fixture.componentRef.setInput('binding', SUPPORT_DESK);
            fixture.componentRef.setInput('conversation', conversation(overrides));
            fixture.detectChanges();

            const marker = fixture.debugElement.query(By.css('.thread-header__section-badge'));
            const tooltip = marker.injector.get(MatTooltip);
            const element = marker.nativeElement as HTMLElement;
            expect(element.getAttribute('role')).toBe('img');
            expect(element.getAttribute('aria-label')).toBe(name);
            expect(element.getAttribute('tabindex')).toBe(tabindex);
            expect(tooltip.disabled ? '' : tooltip.message).toBe(note);
        }
    );

    it.each([
        { case: 'the bot', overrides: {}, label: 'Bot', tone: 'neutral' },
        {
            case: 'a visitor awaiting a person',
            overrides: { mode: 'awaiting_human' },
            label: 'Awaiting human',
            tone: 'orange',
        },
        { case: 'an operator', overrides: { mode: 'human' }, label: 'Human', tone: 'info' },
        // Closed replaces the mode: nobody is on it any more, whoever was.
        {
            case: 'a closed conversation',
            overrides: { mode: 'human', status: 'closed' },
            label: 'Closed',
            tone: 'neutral',
        },
    ] as const)('shows the mode of $case on phones', ({ overrides, label, tone }) => {
        (TestBed.inject(PhoneLayoutService).isPhone as WritableSignal<boolean>).set(true);
        fixture = TestBed.createComponent(ChatThreadHeaderComponent);
        fixture.componentRef.setInput('binding', SUPPORT_DESK);
        fixture.componentRef.setInput('conversation', conversation(overrides));
        fixture.detectChanges();

        const badge = (fixture.nativeElement as HTMLElement).querySelector('.mode-badge .status-badge')!;
        expect(badge.querySelector('.status-badge__label')?.textContent?.trim()).toBe(label);
        expect(badge.classList).toContain(`status-badge--${tone}`);
    });
});
