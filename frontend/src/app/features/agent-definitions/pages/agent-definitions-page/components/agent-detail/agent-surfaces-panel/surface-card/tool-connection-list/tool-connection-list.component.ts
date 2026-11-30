import { Component, input, output } from '@angular/core';
import { MatTooltip } from '@angular/material/tooltip';
import { AppSvgIconComponent } from '@shared/components';

import { SurfacePythonTool } from '../../../../../../../models/surface.model';
import { SurfaceToolOption } from '../../../../../../../models/surface-card.model';
import { ToolConnectionEditorComponent } from '../tool-connection-editor/tool-connection-editor.component';

export interface ToolConnectionEdit {
    index: number;
    connection: SurfacePythonTool;
}

/** The connections of one python tool on a surface, each with its editor, and a button to connect the tool again. */
@Component({
    selector: 'app-tool-connection-list',
    imports: [AppSvgIconComponent, MatTooltip, ToolConnectionEditorComponent],
    templateUrl: './tool-connection-list.component.html',
    styleUrl: './tool-connection-list.component.scss',
})
export class ToolConnectionListComponent {
    readonly tool = input.required<SurfaceToolOption>();
    readonly connections = input.required<readonly SurfacePythonTool[]>();
    readonly readOnly = input(false);
    readonly connectionChange = output<ToolConnectionEdit>();
    readonly removeConnection = output<number>();
    readonly addConnection = output<void>();
}
