import { Component, input, output } from '@angular/core';
import { MatTooltip } from '@angular/material/tooltip';
import { AppSvgIconComponent } from '@shared/components';
import { TooltipOnOverflowDirective } from '@shared/directives';

import { SurfacePythonTool } from '../../../../../../../models/surface.model';
import { missingConnectionSettings, SurfaceToolOption } from '../../../../../../../models/surface-card.model';

/**
 * The connections of one python tool on a surface, by name. A connection opens its details on click; a button
 * connects the tool once more.
 */
@Component({
    selector: 'app-tool-connection-list',
    imports: [AppSvgIconComponent, MatTooltip, TooltipOnOverflowDirective],
    templateUrl: './tool-connection-list.component.html',
    styleUrl: './tool-connection-list.component.scss',
})
export class ToolConnectionListComponent {
    readonly tool = input.required<SurfaceToolOption>();
    readonly connections = input.required<readonly SurfacePythonTool[]>();
    readonly readOnly = input(false);
    readonly openConnection = output<number>();
    readonly removeConnection = output<number>();
    readonly addConnection = output<void>();

    protected displayName(connection: SurfacePythonTool): string {
        return connection.name || this.tool().name;
    }

    protected isIncomplete(connection: SurfacePythonTool): boolean {
        return missingConnectionSettings(this.tool().settingVariables ?? [], connection.settings).length > 0;
    }
}
