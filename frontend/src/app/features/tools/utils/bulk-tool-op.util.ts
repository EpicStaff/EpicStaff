import { ConfirmationDialogData } from '@shared/components';
import { escapeHtml, pluralize, recycleBinNotice } from '@shared/utils';

// Delete-confirmation dialog builders

interface ToolUsageCounts {
    agentSurfaceCount: number;
    sharedSurfaceCount: number;
    inlineSurfaceCount: number;
}

function totalUsage(tool: ToolUsageCounts): number {
    return tool.agentSurfaceCount + tool.sharedSurfaceCount + tool.inlineSurfaceCount;
}

/** `<strong>1 agent tool surface</strong>, <strong>0 shared tool surfaces</strong>, and <strong>2 inline usages</strong>` */
function usageCounts(tool: ToolUsageCounts): string {
    return (
        `<strong>${pluralize(tool.agentSurfaceCount, 'agent tool surface', 'agent tool surfaces')}</strong>, ` +
        `<strong>${pluralize(tool.sharedSurfaceCount, 'shared tool surface', 'shared tool surfaces')}</strong>, ` +
        `and <strong>${pluralize(tool.inlineSurfaceCount, 'inline usage', 'inline usages')}</strong>`
    );
}

/**
 * Bulk delete of tools that have no agent/project usages.
 */
export function buildUnusedDeleteDialog(
    count: number,
    entityLabel: string,
    entityLabelPlural: string,
    retentionDays: number | null
): ConfirmationDialogData {
    return {
        title: count === 1 ? 'Delete Unused Tool?' : 'Delete Unused Tools?',
        message:
            `You are about to delete <strong>${pluralize(count, entityLabel, entityLabelPlural)}</strong> ` +
            `that aren't connected to any agents. ${recycleBinNotice(retentionDays, count)}`,
        confirmText: 'Delete',
        cancelText: 'Cancel',
        type: 'danger',
    };
}

/**
 * Single-tool delete with a "Caution" block that summarises
 * the surface dependencies (agent / shared / inline) that will be broken.
 */
export function buildSingleDeleteWithUsageDialog(
    toolName: string,
    agentSurfaceCount: number,
    sharedSurfaceCount: number,
    inlineCount: number,
    retentionDays: number | null
): ConfirmationDialogData {
    const safeName = escapeHtml(toolName);
    const counts = usageCounts({ agentSurfaceCount, sharedSurfaceCount, inlineSurfaceCount: inlineCount });
    return {
        title: 'Delete Tool?',
        message: `You are about to delete <strong>${safeName}</strong>. ${recycleBinNotice(retentionDays)}`,
        cautionTitle: 'Caution',
        caution:
            `This tool is currently connected to ${counts}. ` +
            `If deleted, it's removed from all of these surfaces, and restoring it won't reconnect them.`,
        confirmText: 'Delete',
        cancelText: 'Cancel',
        type: 'danger',
    };
}

/**
 * Bulk selected delete. Only the tools that are used get the dependency warning and a usage line,
 * sorted by total usage descending so the heaviest dependencies come first in the collapsible list.
 * A selection of unused tools gets a plain confirmation.
 */
export function buildBulkSelectedDeleteDialog(
    tools: ({ id: number; name: string } & ToolUsageCounts)[],
    retentionDays: number | null
): ConfirmationDialogData {
    const count = tools.length;
    const deleteSentence =
        `You are about to delete <strong>${pluralize(count, 'tool', 'tools')}</strong>. ` +
        recycleBinNotice(retentionDays, count);
    const dialog: ConfirmationDialogData = {
        title: count === 1 ? 'Delete Tool?' : 'Delete Tools?',
        message: deleteSentence,
        confirmText: 'Delete',
        cancelText: 'Cancel',
        type: 'danger',
    };

    const used = tools.filter((tool) => totalUsage(tool) > 0).sort((a, b) => totalUsage(b) - totalUsage(a));
    if (used.length === 0) return dialog;

    const listItems = used
        .map((tool) => `<li><strong>${escapeHtml(tool.name)}</strong> is connected to ${usageCounts(tool)}.</li>`)
        .join('');
    const usedNote = used.length < count ? ` ${used.length} of them ${used.length === 1 ? 'is' : 'are'} in use.` : '';
    return {
        ...dialog,
        message:
            'This breaks existing dependencies across agent, shared, and inline tool surfaces. ' +
            `Restoring ${count === 1 ? 'the tool' : 'the tools'} won't reconnect them.`,
        caution: `<details open><summary>${deleteSentence}${usedNote}</summary><ul>${listItems}</ul></details>`,
    };
}
