import { computed, Injectable, signal } from '@angular/core';

import { ToolKind } from '../../tools/pages/tools-list-page/components/tool-card/tool-card.model';

export interface DraggedTool {
    kind: ToolKind;
    id: number;
    name: string;
    description: string;
    builtIn: boolean;
}

/**
 * Tracks the tool currently being native-dragged from the explorer's Tools section, so label chips and surface
 * cards can act as drop targets.
 */
@Injectable({ providedIn: 'root' })
export class ToolDragService {
    private readonly draggedSignal = signal<DraggedTool | null>(null);
    private readonly draggedToolsSignal = signal<DraggedTool[]>([]);

    /** The row the user grabbed. */
    readonly dragged = this.draggedSignal.asReadonly();
    /** The whole drag set: the grabbed row plus the rest of the multi-selection when it was part of it. */
    readonly draggedTools = this.draggedToolsSignal.asReadonly();
    readonly isDragging = computed(() => this.draggedSignal() != null);

    start(tool: DraggedTool, tools: DraggedTool[] = [tool]): void {
        this.draggedSignal.set(tool);
        this.draggedToolsSignal.set(tools.length ? tools : [tool]);
    }

    end(): void {
        this.draggedSignal.set(null);
        this.draggedToolsSignal.set([]);
    }
}
