import { NO_ERRORS_SCHEMA, signal, WritableSignal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { MarkdownComponent } from 'ngx-markdown';
import type { Mock } from 'vitest';

import { UserPreferencesService } from '../../../../../../services/auth/user-preferences.service';
import type { ItemType } from '../../../../libs/openai/client';
import { ChatsService } from '../../../../services/chats.service';
import { ConsoleService } from '../../../../services/console.service';
import { ChatMessagesComponent } from './chat-messages.component';

const SCROLL_HEIGHT_BEFORE = 1000;
const SCROLL_HEIGHT_AFTER = 1400;
const CLIENT_HEIGHT = 400;
/** 1000 - 400 - 500 = 100px from the bottom: the edge of "pinned". */
const SCROLL_TOP_AT_PIN_EDGE = 500;
/** 1000 - 400 - 100 = 500px from the bottom: the user has scrolled up. */
const SCROLL_TOP_SCROLLED_UP = 100;

function message(id: string, role: 'user' | 'assistant', transcript: string): ItemType {
    return {
        id,
        object: 'realtime.item',
        type: 'message',
        status: 'completed',
        role,
        content: [],
        formatted: { transcript },
    } as unknown as ItemType;
}

interface Harness {
    fixture: ComponentFixture<ChatMessagesComponent>;
    items: WritableSignal<ItemType[]>;
    scrollTo: Mock;
    /** Moves the host's scroll position the way the user would and fires its `scroll` event. */
    scrollUserTo(scrollTop: number): void;
    /** Makes the content taller, as rendering a new message would. */
    growContentTo(scrollHeight: number): void;
    render(): Promise<void>;
}

async function setUp(initialItems: ItemType[]): Promise<Harness> {
    const items = signal<ItemType[]>(initialItems);

    TestBed.configureTestingModule({
        providers: [
            { provide: ConsoleService, useValue: { items, isConversationConnected: signal(true) } },
            { provide: ChatsService, useValue: { selectedAgentVM$: signal(null) } },
            { provide: UserPreferencesService, useValue: { displayZone: signal('UTC') } },
        ],
    });
    // The app's Markdown setup is not available here; the element stays bare.
    TestBed.overrideComponent(ChatMessagesComponent, {
        remove: { imports: [MarkdownComponent] },
        add: { schemas: [NO_ERRORS_SCHEMA] },
    });

    const fixture = TestBed.createComponent(ChatMessagesComponent);
    const host = fixture.nativeElement as HTMLElement;

    // jsdom computes no layout: the host's scroll geometry is stubbed.
    let scrollHeight = SCROLL_HEIGHT_BEFORE;
    let scrollTop = SCROLL_HEIGHT_BEFORE - CLIENT_HEIGHT;
    Object.defineProperty(host, 'scrollHeight', { configurable: true, get: () => scrollHeight });
    Object.defineProperty(host, 'clientHeight', { configurable: true, get: () => CLIENT_HEIGHT });
    Object.defineProperty(host, 'scrollTop', {
        configurable: true,
        get: () => scrollTop,
        set: (value: number) => (scrollTop = value),
    });
    const scrollTo = vi.fn();
    Object.defineProperty(host, 'scrollTo', { configurable: true, value: scrollTo });

    const render = async (): Promise<void> => {
        fixture.detectChanges();
        await fixture.whenStable();
    };

    await render();
    scrollTo.mockClear();

    return {
        fixture,
        items,
        scrollTo,
        scrollUserTo: (value: number) => {
            scrollTop = value;
            host.dispatchEvent(new Event('scroll'));
        },
        growContentTo: (value: number) => (scrollHeight = value),
        render,
    };
}

describe('ChatMessagesComponent scrolling', () => {
    it('scrolls to the bottom when the user sends a message, even after scrolling up', async () => {
        const chat = await setUp([message('a1', 'assistant', 'Hello')]);
        chat.scrollUserTo(SCROLL_TOP_SCROLLED_UP);

        chat.items.set([...chat.items(), message('u1', 'user', 'Hi there')]);
        chat.growContentTo(SCROLL_HEIGHT_AFTER);
        await chat.render();

        expect(chat.scrollTo).toHaveBeenLastCalledWith(expect.objectContaining({ top: SCROLL_HEIGHT_AFTER }));
    });

    describe('assistant output follows the bottom only while the user is near it', () => {
        const NEW_ASSISTANT_ITEM = (current: ItemType[]): ItemType[] => [
            ...current,
            message('a2', 'assistant', 'Reply'),
        ];
        const STREAMED_TRANSCRIPT = (current: ItemType[]): ItemType[] => [
            current[0],
            message('a1', 'assistant', 'Hello, how can I help you today?'),
        ];

        it.each([
            { change: 'a new assistant message', update: NEW_ASSISTANT_ITEM },
            { change: 'a streamed transcript update', update: STREAMED_TRANSCRIPT },
        ])('scrolls to the bottom on $change when pinned', async ({ update }) => {
            const chat = await setUp([message('u1', 'user', 'Hi'), message('a1', 'assistant', 'Hello')]);
            chat.scrollUserTo(SCROLL_TOP_AT_PIN_EDGE);

            chat.items.set(update(chat.items()));
            chat.growContentTo(SCROLL_HEIGHT_AFTER);
            await chat.render();

            expect(chat.scrollTo).toHaveBeenLastCalledWith(expect.objectContaining({ top: SCROLL_HEIGHT_AFTER }));
        });

        it.each([
            { change: 'a new assistant message', update: NEW_ASSISTANT_ITEM },
            { change: 'a streamed transcript update', update: STREAMED_TRANSCRIPT },
        ])('leaves the scroll position alone on $change when scrolled up', async ({ update }) => {
            const chat = await setUp([message('u1', 'user', 'Hi'), message('a1', 'assistant', 'Hello')]);
            chat.scrollUserTo(SCROLL_TOP_SCROLLED_UP);

            chat.items.set(update(chat.items()));
            chat.growContentTo(SCROLL_HEIGHT_AFTER);
            await chat.render();

            expect(chat.scrollTo).not.toHaveBeenCalled();
        });
    });

    describe('when the floating controls bar changes height (bottomInset)', () => {
        it('keeps the last message visible when pinned', async () => {
            const chat = await setUp([message('a1', 'assistant', 'Hello')]);

            chat.fixture.componentRef.setInput('bottomInset', 120);
            chat.growContentTo(SCROLL_HEIGHT_AFTER);
            await chat.render();

            expect(chat.scrollTo).toHaveBeenLastCalledWith(expect.objectContaining({ top: SCROLL_HEIGHT_AFTER }));
        });

        it('leaves the scroll position alone when scrolled up', async () => {
            const chat = await setUp([message('a1', 'assistant', 'Hello')]);
            chat.scrollUserTo(SCROLL_TOP_SCROLLED_UP);

            chat.fixture.componentRef.setInput('bottomInset', 120);
            await chat.render();

            expect(chat.scrollTo).not.toHaveBeenCalled();
        });
    });
});
