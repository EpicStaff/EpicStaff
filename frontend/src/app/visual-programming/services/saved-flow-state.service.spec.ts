import { TestBed } from '@angular/core/testing';
import { NodeType } from '@shared/models';

import { HumanApprovalNodeData } from '../core/models/human-approval-node.model';
import { NodeModel } from '../core/models/node.model';
import { FlowService } from './flow.service';
import { SavedFlowStateService } from './saved-flow-state.service';
import { UndoRedoService } from './undo-redo.service';

function node(id: string, backendId: number | null): NodeModel {
    return {
        id,
        backendId,
        type: NodeType.PYTHON,
        node_name: id,
        data: {},
        position: { x: 0, y: 0 },
        ports: [],
        size: { width: 100, height: 100 },
        input_map: {},
        output_variable_path: null,
    } as unknown as NodeModel;
}

describe('SavedFlowStateService — unsaved changes', () => {
    let flowService: FlowService;
    let savedFlowState: SavedFlowStateService;
    let undoRedo: UndoRedoService;

    beforeEach(() => {
        flowService = TestBed.inject(FlowService);
        savedFlowState = TestBed.inject(SavedFlowStateService);
        undoRedo = TestBed.inject(UndoRedoService);
        flowService.setFlow({
            nodes: [node('keep', 11), node('removed', 12)],
            connections: [],
            storageFilePermissions: [],
        });
    });

    it('is dirty when undo restores a node a save already deleted, keeping its backend id, and clean again after redo', () => {
        undoRedo.stateChanged();
        flowService.deleteSelections({ fNodeIds: ['removed'], fConnectionIds: [] });
        savedFlowState.setSavedFlow(flowService.getFlowState());
        expect(savedFlowState.hasUnsavedChanges()).toBe(false);

        undoRedo.onUndo();

        expect(savedFlowState.hasUnsavedChanges()).toBe(true);
        expect(flowService.nodes().find((n) => n.id === 'removed')?.backendId).toBe(12);

        undoRedo.onRedo();

        expect(savedFlowState.hasUnsavedChanges()).toBe(false);
    });

    it('is not dirty when only the server answer about active approvers differs, but is when the approvers do', () => {
        const approval = (data: Partial<HumanApprovalNodeData>) =>
            ({ ...node('approval', 13), type: NodeType.HUMAN_APPROVAL, data }) as unknown as NodeModel;
        flowService.setFlow({
            nodes: [approval({ approver_user_ids: [7], has_active_approvers: true })],
            connections: [],
            storageFilePermissions: [],
        });
        savedFlowState.setSavedFlow(flowService.getFlowState());

        flowService.updateNode(approval({ approver_user_ids: [7], has_active_approvers: false }));
        expect(savedFlowState.hasUnsavedChanges()).toBe(false);

        flowService.updateNode(approval({ approver_user_ids: [8], has_active_approvers: false }));
        expect(savedFlowState.hasUnsavedChanges()).toBe(true);
    });
});
