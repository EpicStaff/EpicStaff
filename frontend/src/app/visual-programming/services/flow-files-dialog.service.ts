import { Dialog } from '@angular/cdk/dialog';
import { inject, Injectable, Injector } from '@angular/core';
import { dialogShellConfig } from '@shared/components';

import { FlowFilesDialogComponent } from '../components/flow-files-dialog/flow-files-dialog.component';

/** Wider than the 560px medium shell: a row holds a path, its access and the nodes that use it. */
const FLOW_FILES_DIALOG_WIDTH = '720px';

/**
 * Opens the Flow files dialog of the editor it belongs to: the toolbar button and a node's Files field both open it
 * here. Listed in FLOW_EDITOR_STATE_PROVIDERS, so a version preview opens it on its own flow, read-only.
 */
@Injectable({ providedIn: 'root' })
export class FlowFilesDialogService {
    private readonly dialog = inject(Dialog);
    // This editor's injector: the dialog then sees this editor's flow and read-only state.
    private readonly injector = inject(Injector);

    /** The flow's Flow files; read-only in a read-only flow. Its edits change the unsaved flow. */
    public open(): void {
        this.dialog.open(
            FlowFilesDialogComponent,
            dialogShellConfig({ injector: this.injector, width: FLOW_FILES_DIALOG_WIDTH })
        );
    }
}
