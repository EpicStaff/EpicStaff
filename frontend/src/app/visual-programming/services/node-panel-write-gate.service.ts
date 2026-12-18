import { inject, Injectable } from '@angular/core';
import { NodeType } from '@shared/models';

import { NodeModel } from '../core/models/node.model';
import { FlowService } from './flow.service';
import { FlowReadOnlyService } from './flow-readonly.service';

/**
 * The one way a node panel writes its node into the flow, whatever the path: the shell's save and autosave, or a panel
 * that writes on its own (a prompt deleted from a decision table, a decision table converted, an explanation of a
 * decision table, a variable created on the Start node from a variable picker). A node that may not be
 * changed here (`FlowReadOnlyService.isNodeReadOnly`, judged on the node as the flow holds it) is never written: a
 * read-only editor, a trigger node without Run on the flow, or a node locked by its files.
 *
 * `providedIn: 'root'` for the live editor; the version preview gets its own instance through
 * FLOW_EDITOR_STATE_PROVIDERS, next to its own FlowService.
 */
@Injectable({ providedIn: 'root' })
export class NodePanelWriteGate {
    private readonly flowService = inject(FlowService);
    private readonly flowReadOnly = inject(FlowReadOnlyService);

    /** Whether a panel may write `node` (its id) into the flow. */
    public mayWrite(node: NodeModel): boolean {
        const held = this.flowService.nodes().find((candidate) => candidate.id === node.id) ?? node;
        return !this.flowReadOnly.isNodeReadOnly(held);
    }

    /** Puts `node`, as its panel edited it, into the flow; nothing when `mayWrite` refuses. True when written. */
    public updateNode(node: NodeModel): boolean {
        if (!this.mayWrite(node)) return false;
        this.flowService.updateNode(node);
        return true;
    }

    /**
     * Creates a flow variable in the Start node's initial state (`FlowService.addVariableAtPath`); nothing when the gate
     * refuses the Start node.
     */
    public addVariableAtPath(
        segments: string[],
        value: unknown
    ): ReturnType<FlowService['addVariableAtPath']> | { ok: false; reason: 'read-only' } {
        const startNode = this.flowService.nodes().find((node) => node.type === NodeType.START);
        if (startNode && !this.mayWrite(startNode)) return { ok: false, reason: 'read-only' };
        return this.flowService.addVariableAtPath(segments, value);
    }
}
