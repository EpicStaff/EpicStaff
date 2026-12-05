import { UpperCasePipe } from '@angular/common';
import { ChangeDetectionStrategy, Component, inject, input, output, signal } from '@angular/core';
import { ActionCode, ResourceCode } from '@shared/models';

import { PermissionsService } from '../../../services/auth/permissions.service';
import { AppSvgIconComponent } from '../app-svg-icon/app-svg-icon.component';

@Component({
    selector: 'app-drag-drop-area',
    templateUrl: './drag-drop-area.component.html',
    styleUrls: ['./drag-drop-area.component.scss'],
    imports: [AppSvgIconComponent, UpperCasePipe],
    changeDetection: ChangeDetectionStrategy.OnPush,
})
export class DragDropAreaComponent {
    private readonly permissionService = inject(PermissionsService);

    allowedTypes = input<readonly string[]>([]);
    permissionResource = input<ResourceCode>();
    actionCode = input<ActionCode>();
    /** Off where the user may not add files to what the area belongs to (e.g. a collection without Edit). */
    readonly enabled = input<boolean>(true);

    filesDropped = output<FileList>();

    isDragging = signal<boolean>(false);

    onDragOver(event: DragEvent): void {
        if (!this.mayDrop()) return;

        event.preventDefault();
        event.stopPropagation();
        this.isDragging.set(this.isExternalFileDrag(event));
    }

    onDragLeave(event: DragEvent): void {
        if (!this.mayDrop()) return;

        event.preventDefault();
        event.stopPropagation();

        const target = event.currentTarget as HTMLElement;
        const rect = target.getBoundingClientRect();
        const { clientX, clientY } = event;

        if (clientX <= rect.left || clientX >= rect.right || clientY <= rect.top || clientY >= rect.bottom) {
            this.isDragging.set(false);
        }
    }

    onDrop(event: DragEvent): void {
        if (!this.mayDrop()) return;

        event.preventDefault();
        event.stopPropagation();
        this.isDragging.set(false);

        if (!this.isExternalFileDrag(event)) {
            return;
        }

        if (event.dataTransfer?.files.length) {
            this.filesDropped.emit(event.dataTransfer.files);
        }
    }

    private mayDrop(): boolean {
        if (!this.enabled()) return false;
        const resource = this.permissionResource();
        return !resource || this.permissionService.can(resource, this.actionCode() ?? ActionCode.Update);
    }

    private isExternalFileDrag(event: DragEvent): boolean {
        const types = event.dataTransfer?.types;
        if (!types || !Array.from(types).includes('Files')) {
            return false;
        }
        for (const type of Array.from(types)) {
            if (type !== 'Files' && type !== 'application/x-moz-file') {
                return false;
            }
        }
        return true;
    }
}
