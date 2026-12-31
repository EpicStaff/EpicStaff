/**
 * Constants for the Classification Decision Table (CDT) module.
 */

// ── Column-kind discriminators ────────────────────────────────────────────────

/** String identifiers used as colId / field / mode discriminators. */
export const CDT_COLUMN_KIND = {
    EXPRESSION: 'expression',
    MANIPULATION: 'manipulation',
} as const;

export type CdtColumnKind = (typeof CDT_COLUMN_KIND)[keyof typeof CDT_COLUMN_KIND];

// ── Column-id prefixes ────────────────────────────────────────────────────────

export const CDT_FIELD_PREFIX = 'field_' as const;
export const CDT_MANIP_PREFIX = 'manip_' as const;

// ── Row heights ───────────────────────────────────────────────────────────────

/**
 * Row height (px) configured in ag-Grid's `gridOptions.rowHeight`.
 * NOTE: intentionally different from CDT_OVERLAY_ROW_HEIGHT — do NOT unify.
 */
export const CDT_GRID_ROW_HEIGHT = 28;
export const CDT_GRID_HEADER_HEIGHT = 56;

/**
 * Row height (px) used by the collapsed-group overlay position calculation.
 * NOTE: intentionally different from CDT_GRID_ROW_HEIGHT — do NOT unify.
 */
export const CDT_OVERLAY_ROW_HEIGHT = 40;

// ── Group collapse animation ──────────────────────────────────────────────────

/** Duration (ms) of the row slide and the overlay glide when a group folds or unfolds. */
export const CDT_GROUP_TOGGLE_ANIMATION_MS = 250;

// ── Expression-builder popup ──────────────────────────────────────────────────

/** Fixed pixel width of the expression-builder popup editor. */
export const CDT_EXPRESSION_EDITOR_POPUP_WIDTH = 660;

// ── LLM label fallback ────────────────────────────────────────────────────────

/** Fallback display label used when no LLM config is selected. */
export const CDT_DEFAULT_LLM_LABEL = 'Default LLM';

/** Fallback display label used when a decision model entry has no config, or its config was deleted. */
export const CDT_NO_DECISION_CONFIG_LABEL = 'No configuration';

// ── Route Code / Continue copy ────────────────────────────────────────────────

/** Route Code cell tooltip and the Continue confirmation; see `cdt-route-continue.util.ts` for the rule. */
export const CDT_ROUTE_CONTINUE_COPY = {
    routeCodeIgnored: 'Route code is ignored. To use it, turn off Continue and connect this output to a node.',
    routeContinueConflict:
        'Use one: this route code is connected and Continue is on. Remove the connection or turn off Continue.',
    /** Canvas toast when a connection is drawn from a route code whose row has Continue on. */
    routePortBlockedByContinue: 'Continue is on for this route code. Turn it off to connect this output.',
    enableContinueDialog: {
        title: 'Enable Continue?',
        message: 'You are about to enable Continue for this Route code.',
        cautionTitle: 'Attention',
        // HTML: the confirmation dialog renders `caution` with [innerHTML] and paints <strong> white.
        caution:
            'The connection from this output to the current node <strong>will be removed</strong>, and the Conditions analysis will continue on the next row.',
        confirmText: 'Enable Continue',
        cancelText: 'Cancel',
    },
    /** Toast when the connection could not be removed, so Continue stays off. */
    enableContinueFailed: "Couldn't remove the connection from this route code, so Continue was not enabled.",
} as const;

// ── Column freeze ─────────────────────────────────────────────────────────────

/** Column group ids of the Expression and Manipulation Params groups. */
export const CDT_EXPR_PARAMS_GROUP_ID = 'expr-params-group';
export const CDT_MANIP_PARAMS_GROUP_ID = 'manip-params-group';

/** The frozen columns may take up at most this share of the table width, so some of the table still scrolls. */
export const CDT_FREEZE_MAX_WIDTH_RATIO = 0.9;

export const CDT_FREEZE_COPY = {
    /** Toast when a freeze is refused for being too wide. */
    tooWide: 'These columns are too wide to freeze.',
} as const;

// ── Header auto-collapse ──────────────────────────────────────────────────────

/** Grid scrollTop (px) past which the panel's node-header block collapses. */
export const CDT_HEADER_COLLAPSE_AT = 24;

/** Grid scrollTop (px) below which it expands again. Lower than the collapse
 *  threshold on purpose: the gap is hysteresis, so a scroll parked near the
 *  boundary cannot flip the header back and forth. */
export const CDT_HEADER_EXPAND_AT = 8;

/**
 * Minimum scrollable overflow (scrollHeight - clientHeight, px) required before the header is
 * allowed to collapse; it gates the collapse direction only, never re-expansion. Collapsing hands
 * ~96px of header height back to the scroller, raising clientHeight and lowering maxScroll by the
 * same amount — so unless the overflow clears CDT_HEADER_EXPAND_AT + 96 = 104, collapsing would
 * clamp scrollTop under the expand threshold and flip the header straight back. 104 is the floor;
 * 120 carries margin. A header that measures taller than that (a note under a model select) raises
 * the minimum to its own height + CDT_HEADER_EXPAND_AT, see `applyHeaderCollapse`.
 */
export const CDT_HEADER_COLLAPSE_MIN_SCROLLABLE = 120;
