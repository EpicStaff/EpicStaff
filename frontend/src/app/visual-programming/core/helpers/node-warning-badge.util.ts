import { MatTooltip } from '@angular/material/tooltip';
import { StatusBadgeTone } from '@shared/components';

/**
 * How serious a node's warning is, as the Issues panel lists it: `blocked` (a missing reference) and `error` (the run
 * is refused) are errors, `warning` is not.
 */
export type NodeWarningKind = 'blocked' | 'error' | 'warning';

/** One warning a node raises on the canvas. */
export interface NodeWarningBadge {
    kind: NodeWarningKind;
    label: string;
    tooltip: string;
}

/**
 * How each kind is drawn, matching the Issues panel: errors red, warnings yellow, each with the panel's icon. A
 * missing reference has no icon.
 */
export const NODE_WARNING_BADGE_STYLES: Readonly<
    Record<NodeWarningKind, { tone: StatusBadgeTone; icon: string | null }>
> = {
    blocked: { tone: 'error', icon: null },
    error: { tone: 'error', icon: 'alert-triangle' },
    warning: { tone: 'warning', icon: 'alert-circle' },
};

/** What a header shows in place of two or more badges: one chip counting them, with every message on its own bulleted line. */
export interface NodeWarningChip {
    label: string;
    tooltip: string;
    tooltipClass: string;
}

/** The one badge a node's header shows, drawn per its `kind`. */
export type NodeHeaderWarning = NodeWarningBadge & { tooltipClass: string };

/** Tooltip class that keeps the line breaks of a chip's message. */
const NODE_WARNING_CHIP_TOOLTIP_CLASS = 'multiline-tooltip';

/** The chip for two or more messages. A single message is shown as its own badge instead. */
export function buildNodeWarningChip(messages: readonly string[]): NodeWarningChip {
    return {
        label: `${messages.length} issues`,
        tooltip: messages.map((message) => `• ${message}`).join('\n'),
        tooltipClass: NODE_WARNING_CHIP_TOOLTIP_CLASS,
    };
}

/**
 * The one badge a header shows for `badges`: the single badge as it is, or a chip counting several, an error when any
 * of them is one, else a warning; null when there are none.
 */
export function buildNodeHeaderWarning(badges: readonly NodeWarningBadge[]): NodeHeaderWarning | null {
    if (badges.length === 0) return null;
    if (badges.length === 1) return { ...badges[0], tooltipClass: '' };
    const kind = badges.some((badge) => badge.kind !== 'warning') ? 'error' : 'warning';
    return { kind, ...buildNodeWarningChip(badges.map((badge) => badge.tooltip || badge.label)) };
}

/** Lets a node name's tooltip show only when the name is cut off, so a name that fits is not announced twice. */
export function enableTooltipOnlyWhenTruncated(tooltip: MatTooltip, nameElement: HTMLElement): void {
    tooltip.disabled = nameElement.scrollWidth <= nameElement.clientWidth;
}
