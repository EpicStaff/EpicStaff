import { StatusBadgeTone } from '@shared/components';

import { ConversationListSection } from './conversation-list-tab.util';
import { sectionView } from './conversation-section.util';

/** How a section of the conversations column is drawn. */
export interface ConversationSectionIcon {
    icon: string;
    // The icon's box beside a section's label; each icon is sized to look as large as the others there. The badge has
    // its own, smaller one.
    size: string;
    // A CSS value.
    color: string;
    // The avatar badge's tone; Closed's muted header colour has no tone, so its badge is neutral.
    tone: StatusBadgeTone;
}

/**
 * Each section's icon: on its header, on the avatar of every row it lists, so a row says which section it is in
 * wherever it scrolls to, and on the avatar in the open conversation's thread header.
 */
export const CONVERSATION_SECTION_ICONS: Readonly<Record<ConversationListSection, ConversationSectionIcon>> = {
    waiting: { icon: 'waiting', size: '12px', color: 'var(--color-status-waiting)', tone: 'orange' },
    in_progress: { icon: 'headset-outline', size: '12px', color: 'var(--color-status-in-progress)', tone: 'success' },
    bot: { icon: 'bot', size: '14px', color: 'var(--accent-color)', tone: 'accent' },
    // Done, so muted.
    closed: { icon: 'closed', size: '12px', color: 'var(--color-text-secondary)', tone: 'neutral' },
    test_open: { icon: 'flask', size: '12px', color: 'var(--color-status-info)', tone: 'info' },
    test_closed: { icon: 'closed', size: '12px', color: 'var(--color-text-secondary)', tone: 'neutral' },
};

/** A conversation's section as the marker badge on its avatar's corner draws it. */
export interface ConversationSectionMarker {
    label: string;
    tone: StatusBadgeTone;
    icon: string;
    // Empty while nobody holds the conversation.
    takenByNote: string;
}

export const sectionMarker = (section: ConversationListSection, holder: string | null): ConversationSectionMarker => {
    const { icon, tone } = CONVERSATION_SECTION_ICONS[section];
    return { label: sectionView(section).label, tone, icon, takenByNote: holder ? `Taken by ${holder}` : '' };
};
