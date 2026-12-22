import { ConfirmationDialogData } from '@shared/components';
import { escapeHtml } from '@shared/utils';

import { FLOW_FILE_ACTION_LABEL, FLOW_FILE_ACTIONS } from '../../core/models/flow-files.model';
import { FlowStorageAccessChange, FlowStorageAccessPreview } from '../../core/models/flow-storage-access-summary.model';

/** A visible row a change of the Flow files removes. */
export interface RemovedFlowFileRow {
    /** The item's path; a folder's ends with "/". */
    path: string;
    /** The folder row that decides the item once its row is gone; null when none the reader sees does. */
    folderPath: string | null;
}

/** Told when the change also changes access the reader can't see; it is never named. */
export const HIDDEN_CHANGES_SENTENCE = "Affected by access you can't see.";

/**
 * The question before the Flow files lose the `removed` rows, from the server's `preview` of the rows without them: per
 * node, what it will get and what it loses ("on it" for the removed item, else the path), and whether access the reader
 * can't see changes too. Removing a row inside a folder resets the item to that folder. Null when nothing changes.
 */
export function flowFilesRemovalQuestion(
    removed: readonly RemovedFlowFileRow[],
    preview: FlowStorageAccessPreview
): ConfirmationDialogData | null {
    const onlyPath = removed.length === 1 ? removed[0].path : null;
    const sentences = [
        ...preview.nodes.flatMap((node) => [
            ...node.gained.flatMap((change) => changeSentence(`${node.node_name} will get`, change, onlyPath)),
            ...node.lost.flatMap((change) => changeSentence(`${node.node_name} loses`, change, onlyPath)),
        ]),
        ...(preview.has_hidden_changes ? [HIDDEN_CHANGES_SENTENCE] : []),
    ];
    if (sentences.length === 0) return null;
    const reset = removed.length === 1 && removed[0].folderPath !== null ? removed[0] : null;
    return {
        title: titleOf(removed, reset),
        message: sentences.join(' '),
        confirmText: reset ? 'Reset' : 'Remove',
        cancelText: 'Cancel',
        type: 'warning',
    };
}

function titleOf(removed: readonly RemovedFlowFileRow[], reset: RemovedFlowFileRow | null): string {
    if (reset) return `Reset ${itemNameOf(reset.path)} to ${reset.folderPath}?`;
    if (removed.length === 1) return `Remove ${itemNameOf(removed[0].path)} from this flow?`;
    return 'Remove these files and folders from this flow?';
}

/** "<node> will get View on it." / "<node> loses Edit on reports/q1.csv."; none when no action applies to the item. */
function changeSentence(subject: string, change: FlowStorageAccessChange, onlyPath: string | null): string[] {
    const path = change.reference_names.storage_file;
    // List exists only on folders.
    const labels = FLOW_FILE_ACTIONS.filter(
        (action) => change.actions.includes(action) && (action !== 'list' || path.endsWith('/'))
    ).map((action) => FLOW_FILE_ACTION_LABEL[action]);
    if (labels.length === 0) return [];
    const target = path === onlyPath ? 'it' : escapeHtml(path);
    return [`${escapeHtml(subject)} ${joinLabels(labels)} on ${target}.`];
}

/** The item's own name: the last part of its path, a folder's with its "/". */
function itemNameOf(path: string): string {
    const isFolder = path.endsWith('/');
    const name = path.replace(/\/+$/, '').split('/').pop() ?? path;
    return isFolder ? `${name}/` : name;
}

/** "View", "List and View", "List, View and Edit". */
function joinLabels(labels: readonly string[]): string {
    if (labels.length < 2) return labels.join('');
    return `${labels.slice(0, -1).join(', ')} and ${labels[labels.length - 1]}`;
}
