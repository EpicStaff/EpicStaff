import {
    ConversationActionContext,
    conversationHolder,
    conversationMenuItems,
    primaryConversationAction,
} from './conversation-actions.util';

const context = (overrides: Partial<ConversationActionContext>): ConversationActionContext => ({
    style: 'support',
    holder: 'none',
    isClosed: false,
    isPhone: false,
    canUse: true,
    isPending: false,
    ...overrides,
});

const ids = (overrides: Partial<ConversationActionContext>): { primary: string | null; menu: string[] } => ({
    primary: primaryConversationAction(context(overrides))?.id ?? null,
    menu: conversationMenuItems(context(overrides)).map(({ id }) => id),
});

describe('conversationHolder', () => {
    it("is the user's or another operator's while taken, and nobody's otherwise", () => {
        expect(conversationHolder({ mode: 'human', assigned_operator_id: 3 }, 3)).toBe('me');
        expect(conversationHolder({ mode: 'human', assigned_operator_id: 7 }, 3)).toBe('other');
        expect(conversationHolder({ mode: 'awaiting_human', assigned_operator_id: null }, 3)).toBe('none');
    });
});

describe('the conversation actions', () => {
    // For each desk style and holder: the main action, the desktop menu, and the phone's menu (no button there).
    it.each([
        // Support: Resolve is the main action whoever holds the conversation, so the desktop menu never has it.
        { style: 'support', holder: 'me', primary: 'resolve', wide: ['release'], phone: ['resolve', 'release'] },
        {
            style: 'support',
            holder: 'other',
            primary: 'resolve',
            wide: ['take-over', 'release'],
            phone: ['resolve', 'take-over', 'release'],
        },
        { style: 'support', holder: 'none', primary: 'resolve', wide: [], phone: ['resolve'] },
        // Ongoing: only the holder has a main action (Done, a release); the close stays in the menu.
        { style: 'ongoing', holder: 'me', primary: 'release', wide: ['close'], phone: ['release', 'close'] },
        {
            style: 'ongoing',
            holder: 'other',
            primary: null,
            wide: ['take-over', 'release', 'close'],
            phone: ['take-over', 'release', 'close'],
        },
        { style: 'ongoing', holder: 'none', primary: null, wide: ['close'], phone: ['close'] },
        // A desk not known yet: no close at all; the holder may still release it.
        { style: null, holder: 'me', primary: 'release', wide: [], phone: ['release'] },
        {
            style: null,
            holder: 'other',
            primary: null,
            wide: ['take-over', 'release'],
            phone: ['take-over', 'release'],
        },
        { style: null, holder: 'none', primary: null, wide: [], phone: [] },
    ] as const)(
        'on a $style desk, held by $holder: $primary, then the menu',
        ({ style, holder, primary, wide, phone }) => {
            expect(ids({ style, holder })).toEqual({ primary, menu: wide });
            expect(ids({ style, holder, isPhone: true })).toEqual({ primary, menu: phone });
        }
    );

    it('offers nothing once closed, nor without chats use', () => {
        for (const style of ['support', 'ongoing', null] as const) {
            for (const holder of ['me', 'other', 'none'] as const) {
                expect(ids({ style, holder, isClosed: true })).toEqual({ primary: null, menu: [] });
                expect(ids({ style, holder, isPhone: true, canUse: false })).toEqual({ primary: null, menu: [] });
            }
        }
    });

    it('disables every menu item while another action runs, the main action on a phone included', () => {
        const items = conversationMenuItems(context({ holder: 'me', isPhone: true, isPending: true }));
        expect(items.map(({ disabled }) => disabled)).toEqual([true, true]);
        expect(
            conversationMenuItems(context({ holder: 'other', isPending: true })).every(({ disabled }) => disabled)
        ).toBe(true);
    });
});
