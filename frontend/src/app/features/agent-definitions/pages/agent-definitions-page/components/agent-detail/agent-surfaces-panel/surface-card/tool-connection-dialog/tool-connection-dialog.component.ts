import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { Component, inject, signal } from '@angular/core';
import { MatTooltip } from '@angular/material/tooltip';
import { AppSvgIconComponent, ButtonComponent } from '@shared/components';
import { EnterSubmitDirective } from '@shared/directives';

import { SurfacePythonTool } from '../../../../../../../models/surface.model';
import { missingConnectionSettings, SurfaceToolOption } from '../../../../../../../models/surface-card.model';
import { ToolConnectionEditorComponent } from '../tool-connection-editor/tool-connection-editor.component';

export interface ToolConnectionDialogData {
    tool: SurfaceToolOption;
    connection: SurfacePythonTool;
    readOnly: boolean;
}

/** One connection of a python tool to a surface: its name, description and settings. Closes with the edited connection on save. */
@Component({
    selector: 'app-tool-connection-dialog',
    imports: [AppSvgIconComponent, ButtonComponent, EnterSubmitDirective, MatTooltip, ToolConnectionEditorComponent],
    templateUrl: './tool-connection-dialog.component.html',
    styleUrl: './tool-connection-dialog.component.scss',
})
export class ToolConnectionDialogComponent {
    protected readonly data = inject<ToolConnectionDialogData>(DIALOG_DATA);
    /** The connection as the editor holds it; the editor itself keeps showing the one it opened with. */
    protected readonly draft = signal<SurfacePythonTool>(this.data.connection);
    /** Set by a save refused for empty required settings; the editor then marks them. */
    protected readonly saveAttempted = signal(false);

    private readonly dialogRef = inject<DialogRef<SurfacePythonTool>>(DialogRef);

    protected save(): void {
        if (this.data.readOnly) return;
        if (missingConnectionSettings(this.data.tool.settingVariables ?? [], this.draft().settings).length > 0) {
            this.saveAttempted.set(true);
            return;
        }
        this.dialogRef.close(this.draft());
    }

    protected close(): void {
        this.dialogRef.close();
    }
}
