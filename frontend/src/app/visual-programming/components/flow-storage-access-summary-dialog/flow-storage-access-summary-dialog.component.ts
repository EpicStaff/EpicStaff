import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { Component, inject } from '@angular/core';
import { toSignal } from '@angular/core/rxjs-interop';
import { MatTooltip } from '@angular/material/tooltip';
import { RouterLink } from '@angular/router';
import { AppSvgIconComponent, HiddenItemLockComponent } from '@shared/components';
import { NodeType } from '@shared/models';
import { catchError, map, of } from 'rxjs';

import {
    FileAccessAction,
    FlowStorageAccessSummaryItem,
    FlowStorageAccessSummaryNode,
} from '../../core/models/flow-storage-access-summary.model';
import { FlowStorageAccessSummaryApiService } from '../../services/flow-storage-access-summary-api.service';

export interface FlowStorageAccessSummaryDialogData {
    flowId: number;
}

/** The node whose panel the dialog was closed to open. */
export interface FlowStorageAccessSummaryNodeRef {
    type: NodeType;
    backendId: number;
}

/** The node kinds that may act on files, by the backend's node model name. */
const NODE_KINDS: Readonly<Record<string, { type: NodeType; label: string }>> = {
    AgentNode: { type: NodeType.AGENT, label: 'Agent' },
    TaskNode: { type: NodeType.TASK, label: 'Task' },
    PythonNode: { type: NodeType.PYTHON, label: 'Python' },
    WebhookTriggerNode: { type: NodeType.WEBHOOK_TRIGGER, label: 'Webhook trigger' },
    ClassificationDecisionTableNode: { type: NodeType.CLASSIFICATION_TABLE, label: 'Classification table' },
    FileExtractorNode: { type: NodeType.FILE_EXTRACTOR, label: 'File extractor' },
    AudioTranscriptionNode: { type: NodeType.AUDIO_TO_TEXT, label: 'Audio to text' },
};

const ACTION_LABELS: Readonly<Record<FileAccessAction, string>> = {
    list: 'List',
    view: 'View',
    edit: 'Edit',
    delete: 'Delete',
};

interface SummaryNodeRow {
    text: string;
    /** Null for a node kind the editor does not know: shown, not opened. */
    ref: FlowStorageAccessSummaryNodeRef | null;
}

interface SummaryFileRow {
    path: string;
    icon: string;
    /** The reader can't see the file: shown by its path, locked, without a link. */
    hidden: boolean;
    nodes: SummaryNodeRow[];
}

/**
 * Read-only: every file and folder the flow's nodes may act on, each with the nodes and their actions
 * ("Agent 'Accountant': View, Edit"). Clicking a node closes the dialog with it, so its panel opens.
 */
@Component({
    selector: 'app-flow-storage-access-summary-dialog',
    imports: [AppSvgIconComponent, HiddenItemLockComponent, MatTooltip, RouterLink],
    templateUrl: './flow-storage-access-summary-dialog.component.html',
    styleUrl: './flow-storage-access-summary-dialog.component.scss',
})
export class FlowStorageAccessSummaryDialogComponent {
    protected readonly dialogRef = inject<DialogRef<FlowStorageAccessSummaryNodeRef>>(DialogRef);
    private readonly data = inject<FlowStorageAccessSummaryDialogData>(DIALOG_DATA);

    /** `undefined` while loading, `null` when the load failed. */
    protected readonly files = toSignal(
        inject(FlowStorageAccessSummaryApiService)
            .getSummary(this.data.flowId)
            .pipe(
                map((items): SummaryFileRow[] | null => items.map(toFileRow)),
                catchError(() => of(null))
            )
    );

    protected openNode(ref: FlowStorageAccessSummaryNodeRef): void {
        this.dialogRef.close(ref);
    }
}

function toFileRow(item: FlowStorageAccessSummaryItem): SummaryFileRow {
    return {
        path: item.path,
        icon: item.item_type === 'folder' ? 'folder' : 'file',
        hidden: item.storage_file === null,
        nodes: item.nodes.map(toNodeRow),
    };
}

function toNodeRow(node: FlowStorageAccessSummaryNode): SummaryNodeRow {
    const kind = NODE_KINDS[node.node_type];
    const actions = node.actions.map((action) => ACTION_LABELS[action]).join(', ');
    return {
        text: `${kind?.label ?? node.node_type} '${node.node_name}': ${actions}`,
        ref: kind ? { type: kind.type, backendId: node.node_id } : null,
    };
}
