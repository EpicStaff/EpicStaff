import { signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { MatTooltip } from '@angular/material/tooltip';
import { By } from '@angular/platform-browser';

import { ProfileService } from '../../../../services/auth/profile.service';
import { ChatConversation } from '../../models/chat.model';
import { ConversationReadMarksService } from '../../services/conversation-read-marks.service';
import { ConversationRowComponent } from './conversation-row.component';

// The conversations listed as unread; the real service keeps them per browser and per user.
class FakeReadMarks {
    readonly unreadIds = signal(new Set<string>());

    isUnread(row: ChatConversation): boolean {
        return this.unreadIds().has(row.id);
    }

    markRead(): void {}
}

// The Take over button collapses its label on overflow, which jsdom cannot measure.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

const NOW = new Date(2026, 9, 12, 14, 30).getTime();
const SIX_MINUTES_AGO = new Date(2026, 9, 12, 14, 24).toISOString();
const TEN_MINUTES_AGO = new Date(2026, 9, 12, 14, 20).toISOString();

const conversation = (overrides: Partial<ChatConversation> = {}): ChatConversation => ({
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
    turns: 12,
    tokens_today: 0,
    turns_today: 0,
    last_message_at: SIX_MINUTES_AGO,
    last_message_preview: 'Where is my order?',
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

// Handed off ten minutes ago and still waiting for a person.
const waiting = (overrides: Partial<ChatConversation> = {}): ChatConversation =>
    conversation({
        mode: 'awaiting_human',
        handoff_at: TEN_MINUTES_AGO,
        visitor_waiting_since: TEN_MINUTES_AGO,
        status: 'open',
        close_reason: null,
        closed_at: null,
        closed_by_user_id: null,
        closed_by_name: null,
        ...overrides,
    });

describe('ConversationRowComponent', () => {
    let fixture: ComponentFixture<ConversationRowComponent>;

    function render(row: ChatConversation, inputs: Record<string, unknown> = {}): HTMLElement {
        fixture = TestBed.createComponent(ConversationRowComponent);
        fixture.componentRef.setInput('conversation', row);
        fixture.componentRef.setInput('now', NOW);
        fixture.componentRef.setInput('section', 'bot');
        Object.entries(inputs).forEach(([key, value]) => fixture.componentRef.setInput(key, value));
        fixture.detectChanges();
        return fixture.nativeElement as HTMLElement;
    }

    const takeOverButton = (): HTMLButtonElement | null =>
        (fixture.nativeElement as HTMLElement).querySelector('.conversation-row__take-over button');

    beforeEach(() => {
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        TestBed.configureTestingModule({
            providers: [
                {
                    provide: ProfileService,
                    useValue: {
                        currentUserSignal: signal({ id: 3, display_name: 'Ada', email: 'ada@x', avatar_url: null }),
                    },
                },
                { provide: ConversationReadMarksService, useValue: new FakeReadMarks() },
            ],
        });
    });

    afterEach(() => vi.unstubAllGlobals());

    it('offers Take over only to a permitted user on a waiting, non-test row they do not hold, and emits it without opening the row', () => {
        render(waiting(), { canTakeOver: true });
        const opened = vi.fn();
        const takeOver = vi.fn();
        fixture.componentInstance.selectRequested.subscribe(opened);
        fixture.componentInstance.takeOverRequested.subscribe(takeOver);
        takeOverButton()!.click();
        expect(takeOver).toHaveBeenCalledTimes(1);
        expect(opened).not.toHaveBeenCalled();

        // Another operator holds it: offered (the take over then asks).
        render(waiting({ mode: 'human', assigned_operator_id: 7 }), { canTakeOver: true });
        expect(takeOverButton()).not.toBeNull();

        render(waiting());
        expect(takeOverButton()).toBeNull();
        render(waiting({ mode: 'human', assigned_operator_id: 3 }), { canTakeOver: true });
        expect(takeOverButton()).toBeNull();
        render(conversation({ mode: 'human', assigned_operator_id: 7 }), { canTakeOver: true });
        expect(takeOverButton()).toBeNull();
        render(waiting({ is_test: true }), { canTakeOver: true });
        expect(takeOverButton()).toBeNull();

        render(waiting(), { canTakeOver: true, isActionPending: true });
        expect(takeOverButton()?.disabled).toBe(true);
    });

    it.each([
        [
            'taken by an operator',
            { mode: 'human', assigned_operator_id: 7, assigned_operator_name: 'Mike' },
            'Taken by Mike',
        ],
        ['held by nobody', {}, ''],
    ] as const)(
        'marks the section of a conversation %s on the avatar, hidden from assistive technology',
        (_case, overrides, note) => {
            render(conversation(overrides), { section: 'in_progress' });

            // The row's own accessible name already says the section and the holder.
            const marker = fixture.debugElement.query(By.css('.conversation-row__section-badge'));
            const tooltip = marker.injector.get(MatTooltip);
            const element = marker.nativeElement as HTMLElement;
            expect(element.getAttribute('aria-hidden')).toBe('true');
            expect(element.getAttribute('tabindex')).toBeNull();
            expect(tooltip.disabled ? '' : tooltip.message).toBe(note);
        }
    );

    it.each([
        ['within the desk response time', 15 * 60_000, 'status-badge--orange'],
        ['past the desk response time', 5 * 60_000, 'status-badge--error'],
    ])('marks a wait %s with %s and opens the row from its chip', (_case, overdueAfterMs, toneClass) => {
        const element = render(waiting(), { rules: { style: 'support', overdueAfterMs } });
        const opened = vi.fn();
        fixture.componentInstance.selectRequested.subscribe(opened);

        const chip = element.querySelector<HTMLElement>('.conversation-row__wait')!;
        expect(chip.querySelector('.status-badge')!.classList).toContain(toneClass);
        chip.click();

        expect(opened).toHaveBeenCalledTimes(1);
    });
});
