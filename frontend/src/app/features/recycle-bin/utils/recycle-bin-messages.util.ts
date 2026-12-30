import { HttpErrorResponse } from '@angular/common/http';
import { ConfirmationDialogData } from '@shared/components';
import { escapeHtml } from '@shared/utils';

import {
    RecycleBinCreatedFlow,
    RecycleBinFailure,
    RecycleBinItem,
    RecycleBinPurgeResult,
    RecycleBinRestoreOutcome,
    RecycleBinRestoreResult,
    RecycleBinTabDefinition,
} from '../models/recycle-bin.model';

export type RecycleBinAction = 'restore' | 'delete';

// The toasts below are plain text: ToastService renders text, not HTML.

/**
 * Restoring brings the item back. The backend says whether its links came back too; when they didn't, they
 * were removed for good.
 */
export function restoreSuccessMessage(outcome: RecycleBinRestoreOutcome): string {
    // A flow version whose flow is in the bin came back in a new flow.
    if (outcome.createdFlow !== null) {
        return `Flow '${outcome.createdFlow.name}' created from version '${outcome.name}'`;
    }
    if (outcome.renamedFrom === null) return `"${outcome.name}" restored. ${linksNote([outcome], 'it')}`;
    // Tools stay linked to a renamed secret, but their code still asks for it by the old name, so the
    // instruction comes first.
    if (isRenamedSecret(outcome)) return `Update tools that read the old name. It's now "${outcome.name}".`;
    return `"${outcome.renamedFrom}" restored as "${outcome.name}", because that name was taken. ${linksNote([outcome], 'it')}`;
}

function isRenamedSecret(outcome: RecycleBinRestoreOutcome): boolean {
    return outcome.source === 'secret' && outcome.renamedFrom !== null;
}

/**
 * What happened to the links: connected again when every item kept them, otherwise not restored. The backend
 * sets `links_restored` from a fixed flag per item type, so it is false even for an item nothing linked to:
 * the "not restored" sentence has to hold when there were no links.
 */
function linksNote(outcomes: readonly RecycleBinRestoreOutcome[], object: string): string {
    return outcomes.every((outcome) => outcome.linksRestored)
        ? `Everything that used ${object} is connected again.`
        : "Links from other items, if any, aren't restored.";
}

/**
 * Toast text for a failed restore or permanent delete. `null` for a 403: the forbidden
 * interceptor already shows the server's message and reloads the permissions.
 */
export function recycleBinActionErrorMessage(
    error: HttpErrorResponse,
    action: RecycleBinAction,
    itemName: string
): string | null {
    const fallback = `Couldn't ${action} "${itemName}". Please try again.`;
    switch (error.status) {
        case 403:
            return null;
        case 404:
            return 'This item is no longer in the recycle bin.';
        default:
            return fallback;
    }
}

/** Like recycleBinActionErrorMessage, for an action on several items or a whole tab. */
export function bulkActionErrorMessage(error: HttpErrorResponse, action: RecycleBinAction): string | null {
    switch (error.status) {
        case 403:
            return null;
        // The backend checks every id first and changes nothing when one is missing.
        case 404:
            return 'Some of these items are no longer in the recycle bin. The list has been refreshed.';
        default:
            return `Couldn't ${action} these items. Please try again.`;
    }
}

// The dialog renders `title` as text and `message` with [innerHTML], so only the message escapes the name.

/** The permanent-delete dialog of one item: a plain confirmation (only emptying the bin asks to type a phrase). */
export function purgeConfirmationDialog(item: RecycleBinItem): ConfirmationDialogData {
    return dangerDialog('Delete permanently?', purgeConfirmationMessage(item));
}

export function purgeConfirmationMessage(item: RecycleBinItem): string {
    // Storage folder names end in "/". Purging a folder also purges what was deleted together with it.
    const isFolder = item.source === 'storage' && item.name.endsWith('/');
    const folderNote = isFolder ? ' Everything that was deleted with it goes too.' : '';
    return `<strong>${escapeHtml(item.name)}</strong> will be deleted for good.${folderNote} You can't undo this.`;
}

// Restoring a flow version whose flow is in the bin

/** The detail line that names a version's flow. */
const FLOW_DETAIL_LABEL = 'Flow';

/**
 * Restoring a flow version whose flow is in the bin creates a new flow from it, so the restore asks first; one
 * dialog for a row and for a selection. `null` when none of `items` will make a flow: they restore right away.
 * Only versions: a surface whose agent is in the bin comes back on its own, as before.
 */
export function newFlowRestoreDialog(items: readonly RecycleBinItem[]): ConfirmationDialogData | null {
    const moved = items.filter((item) => item.source === 'flow_version' && item.ownerInBin);
    if (moved.length === 0) return null;
    if (items.length === 1) {
        const flow = flowName(moved[0]);
        const flowPart = flow === null ? 'a flow' : `the flow <strong>${escapeHtml(flow)}</strong>`;
        return newFlowDialog(
            'Its flow is in the recycle bin',
            `<strong>${escapeHtml(moved[0].name)}</strong> belongs to ${flowPart}, which is in the recycle bin. ` +
                'Restoring it creates a new flow from this version. The old flow stays in the recycle bin.',
            'Create flow'
        );
    }
    // Versions of one binned flow come back in one new flow. The flow is told by its id, as two binned flows can
    // share a name; a version without an owner id counts on its own.
    const newFlows = new Set(moved.map((item) => item.ownerId ?? item.key)).size;
    const belong = moved.length === 1 ? 'belongs to a flow' : 'belong to flows';
    return newFlowDialog(
        'Some flows are in the recycle bin',
        `${moved.length} of ${items.length} versions ${belong} in the recycle bin. ` +
            `${flowCount(newFlows)} will be created.`,
        newFlows === 1 ? 'Create flow' : 'Create flows'
    );
}

/**
 * The warning before a restore that brings virtual environments back without custom libraries deleted since they
 * were binned; null when none of `items` lost one.
 */
export function missingLibrariesRestoreDialog(items: readonly RecycleBinItem[]): ConfirmationDialogData | null {
    const affected = items.filter((item) => item.missingCustomLibraries.length > 0);
    if (affected.length === 0) return null;
    return {
        title: 'Restore without custom libraries?',
        message: affected.length === 1 ? oneVenvWithoutLibraries(affected[0]) : severalVenvsWithoutLibraries(affected),
        type: 'warning',
        confirmText: 'Restore without them',
        cancelText: 'Cancel',
    };
}

/** How many library names the warning lists before it counts the rest. */
const MAX_NAMED_LIBRARIES = 5;

function oneVenvWithoutLibraries(item: RecycleBinItem): string {
    const names = item.missingCustomLibraries;
    const shown = names.slice(0, MAX_NAMED_LIBRARIES).join(', ');
    const more = names.length > MAX_NAMED_LIBRARIES ? ` and ${names.length - MAX_NAMED_LIBRARIES} more` : '';
    return (
        `The custom libraries ${escapeHtml(shown)}${more} no longer exist. ` +
        `Restore <strong>${escapeHtml(item.name)}</strong> without them?`
    );
}

function severalVenvsWithoutLibraries(items: readonly RecycleBinItem[]): string {
    return (
        `${items.length} virtual environments install custom libraries that no longer exist. ` +
        'Restore them without these libraries?'
    );
}

/** The warning a restore of `items` needs first, if any: a new flow, or venvs without some libraries. */
export function restoreDialog(items: readonly RecycleBinItem[]): ConfirmationDialogData | null {
    return newFlowRestoreDialog(items) ?? missingLibrariesRestoreDialog(items);
}

function newFlowDialog(title: string, message: string, confirmText: string): ConfirmationDialogData {
    return { title, message, type: 'warning', confirmText, cancelText: 'Cancel' };
}

function flowName(item: RecycleBinItem): string | null {
    const detail = item.details.find((line) => line.label === FLOW_DETAIL_LABEL);
    return detail?.format === 'text' ? detail.value : null;
}

function flowCount(count: number): string {
    return `${count} new ${count === 1 ? 'flow' : 'flows'}`;
}

/** The distinct flows a restore created (versions of one binned flow share theirs). */
export function createdFlows(result: RecycleBinRestoreResult): RecycleBinCreatedFlow[] {
    const byId = new Map<number, RecycleBinCreatedFlow>();
    for (const outcome of result.restored) {
        if (outcome.createdFlow !== null) byId.set(outcome.createdFlow.id, outcome.createdFlow);
    }
    return [...byId.values()];
}

// Bulk actions

/** How many names a dialog or toast lists before "…and N more". */
const LISTED_NAMES = 3;

/** `"a", "b", "c" and 4 more` (plain text) or with each name in <strong> (dialog HTML). */
function listNames(names: readonly string[], total: number, html: boolean): string {
    const shown = names
        .slice(0, LISTED_NAMES)
        .map((name) => (html ? `<strong>${escapeHtml(name)}</strong>` : `"${name}"`));
    const rest = total - shown.length;
    if (rest <= 0) {
        return shown.length > 1 ? `${shown.slice(0, -1).join(', ')} and ${shown.at(-1)}` : (shown[0] ?? '');
    }
    return `${shown.join(', ')} and ${rest} more`;
}

function itemCount(count: number): string {
    return `${count} ${count === 1 ? 'item' : 'items'}`;
}

/** The phrase "Empty recycle bin" asks to type: the one action here that deletes things the user didn't pick. */
export const EMPTY_RECYCLE_BIN_PHRASE = 'empty-recycle-bin';

export function purgeSelectedConfirmationDialog(names: readonly string[]): ConfirmationDialogData {
    return dangerDialog(
        'Delete permanently?',
        `${listNames(names, names.length, true)} will be deleted for good. You can't undo this.`
    );
}

/** Empties every tab (a superadmin's, so all of them); `tabs` are the tabs the page shows. */
export function emptyRecycleBinConfirmationDialog(tabs: readonly RecycleBinTabDefinition[]): ConfirmationDialogData {
    const labels = tabs.map((tab) => `<strong>${escapeHtml(tab.label)}</strong>`).join(', ');
    return dangerDialog(
        'Empty the recycle bin?',
        `Everything on these tabs will be deleted for good: ${labels}. You can't undo this.`,
        EMPTY_RECYCLE_BIN_PHRASE
    );
}

/** `phrase`, when given, must be typed to confirm: a frontend-only safeguard, the purge endpoints take none. */
function dangerDialog(title: string, message: string, phrase?: string): ConfirmationDialogData {
    return {
        title,
        message,
        type: 'danger',
        confirmText: 'Delete permanently',
        cancelText: 'Cancel',
        ...(phrase ? { verification: { phrase } } : {}),
    };
}

/**
 * Success toast of a restore: the single-item wording for one item, else totals with the renames.
 * `null` when nothing was restored.
 */
export function restoreResultMessage(result: RecycleBinRestoreResult): string | null {
    const { restored } = result;
    if (restored.length === 0) return null;
    if (restored.length === 1) return restoreSuccessMessage(restored[0]);
    const renamed = restored.filter((outcome) => outcome.renamedFrom !== null);
    const renames = renamed.slice(0, LISTED_NAMES).map((outcome) => `${outcome.renamedFrom} → ${outcome.name}`);
    const moreRenames = renamed.length - renames.length;
    const renameList = `${renames.join(', ')}${moreRenames > 0 ? ` and ${moreRenames} more` : ''}`;
    const links = linksNote(restored, 'them');
    // A bulk restore is one tab, so these are all secrets. The instruction goes before the list of renames.
    if (restored.some(isRenamedSecret)) {
        const oldNames = renamed.length === 1 ? 'the old name' : 'the old names';
        return `${restored.length} restored. Update tools that read ${oldNames}: ${renameList}. ${links}`;
    }
    const renameNote = renamed.length === 0 ? '' : `, ${renamed.length} renamed: ${renameList}`;
    const newFlows = createdFlows(result).length;
    const newFlowsNote = newFlows === 0 ? '' : ` ${flowCount(newFlows)} created.`;
    return `${restored.length} restored${renameNote}.${newFlowsNote} ${links}`;
}

/** Success toast of a permanent delete; `itemName` for a single row. `null` when nothing was deleted. */
export function purgeResultMessage(result: RecycleBinPurgeResult, itemName?: string): string | null {
    if (result.purgedCount === 0) return null;
    if (result.purgedCount === 1 && itemName !== undefined) return `"${itemName}" deleted permanently.`;
    return `${itemCount(result.purgedCount)} deleted permanently.`;
}

/** Error toast for the items a bulk action skipped (the others went ahead). `null` when none failed. */
export function failedItemsMessage(action: RecycleBinAction, failed: readonly RecycleBinFailure[]): string | null {
    if (failed.length === 0) return null;
    const shown = failed.slice(0, LISTED_NAMES).map((failure) => `"${failure.name}": ${failure.message}`);
    const rest = failed.length - shown.length;
    return `Couldn't ${action} ${itemCount(failed.length)}. ${shown.join(' ')}${rest > 0 ? ` …and ${rest} more.` : ''}`;
}

/** Warning toast when emptying stopped with items it didn't get to (besides the failed ones). `null` for none. */
export function leftInBinMessage(leftCount: number): string | null {
    if (leftCount <= 0) return null;
    return `${itemCount(leftCount)} ${leftCount === 1 ? 'is' : 'are'} still in the recycle bin. Try emptying it again.`;
}
