/** The status a badge stands for; each one maps to a status colour token. */
export type StatusBadgeTone = 'success' | 'error' | 'warning' | 'orange' | 'info' | 'neutral' | 'accent';

/**
 * Each tone's colour, for a mark that is not a badge but stands for the same status (a filter option's icon, a
 * dot): the same tokens status-badge.component.scss paints the badge's text with.
 */
export const STATUS_BADGE_TONE_COLORS: Readonly<Record<StatusBadgeTone, string>> = {
    success: 'var(--color-ks-status-new)',
    error: 'var(--color-status-error)',
    warning: 'var(--color-status-warning)',
    orange: 'var(--color-status-waiting)',
    info: 'var(--color-status-info)',
    neutral: 'var(--color-text-secondary)',
    accent: 'var(--accent-color)',
};

/**
 * `chip`: 28px, the status colour's 8% tint behind its text.
 * `text`: 20px, the coloured text alone, for places where a filled chip is too heavy.
 */
export type StatusBadgeVariant = 'chip' | 'text';
