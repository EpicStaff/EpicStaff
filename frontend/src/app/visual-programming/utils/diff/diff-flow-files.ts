import { HIDDEN_FILE_NAME } from '@shared/models';

import { FLOW_FILE_ACTION_LABEL, FLOW_FILE_ACTIONS, FlowFilePermission } from '../../core/models/flow-files.model';
import { FieldChangeStatus, FlowFileDiffEntry } from './types';

type VisibleFlowFilePermission = FlowFilePermission & { storage_file: number };

/**
 * The Flow files of both sides of a diff, by storage file. A row of a file the reader can't view has no storage file:
 * it is left out, since a restore leaves such rows exactly as they are now.
 */
export class DiffFlowFileRows {
    /** Whether a restore writes the version's rows: `false` for a version that stored none (`versionRows` null). */
    public readonly restoresFlowFiles: boolean;
    private readonly currentById: ReadonlyMap<number, VisibleFlowFilePermission>;
    private readonly versionById: ReadonlyMap<number, VisibleFlowFilePermission>;

    constructor(currentRows: readonly FlowFilePermission[], versionRows: readonly FlowFilePermission[] | null) {
        this.restoresFlowFiles = versionRows !== null;
        this.currentById = visibleRowsById(currentRows);
        this.versionById = visibleRowsById(versionRows ?? []);
    }

    /** The path of the file's row on `side`, else on the other side; `null` when neither has it by name. */
    public pathOf(storageFileId: number, side: 'current' | 'version'): string | null {
        const [own, other] =
            side === 'current' ? [this.currentById, this.versionById] : [this.versionById, this.currentById];
        return rowPath(own.get(storageFileId)) ?? rowPath(other.get(storageFileId));
    }

    /** The rows a restore adds, removes or gives other actions; none when it leaves the rows as they are. */
    public changes(): FlowFileDiffEntry[] {
        if (!this.restoresFlowFiles) return [];
        const storageFileIds = new Set([...this.versionById.keys(), ...this.currentById.keys()]);
        return [...storageFileIds].flatMap((storageFileId): FlowFileDiffEntry[] => {
            const currentRow = this.currentById.get(storageFileId);
            const versionRow = this.versionById.get(storageFileId);
            const current = currentRow ? actionLabels(currentRow) : null;
            const version = versionRow ? actionLabels(versionRow) : null;
            if (current && version && current.join() === version.join()) return [];
            const status: FieldChangeStatus = !current ? 'added' : !version ? 'deleted' : 'changed';
            const name = this.pathOf(storageFileId, versionRow ? 'version' : 'current') ?? HIDDEN_FILE_NAME;
            return [{ name, status, current, version }];
        });
    }
}

function visibleRowsById(rows: readonly FlowFilePermission[]): Map<number, VisibleFlowFilePermission> {
    return new Map(
        rows
            .filter((row): row is VisibleFlowFilePermission => row.storage_file !== null)
            .map((row) => [row.storage_file, row])
    );
}

function rowPath(row: FlowFilePermission | undefined): string | null {
    return row?.reference_names?.storage_file ?? null;
}

/** The row's actions as the UI names them, in the order of the action matrix's columns. */
function actionLabels(row: FlowFilePermission): string[] {
    return FLOW_FILE_ACTIONS.filter((action) => row.actions.includes(action)).map(
        (action) => FLOW_FILE_ACTION_LABEL[action]
    );
}
