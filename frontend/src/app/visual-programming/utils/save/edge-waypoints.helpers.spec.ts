import { TestBed } from '@angular/core/testing';

import { ConnectionModel } from '../../core/models/connection.model';
import { FlowService } from '../../services/flow.service';
import { SavedFlowStateService } from '../../services/saved-flow-state.service';

function connection(waypoints: { x: number; y: number }[], userAdjustedWaypoints: boolean): ConnectionModel {
    return {
        id: 'c',
        sourceNodeId: 'a',
        targetNodeId: 'b',
        data: { id: 50 },
        waypoints,
        userAdjustedWaypoints,
    } as unknown as ConnectionModel;
}

/** Bends the router draws are never saved, so they must not mark the flow as changed; hand-placed ones must. */
describe('unsaved changes from edge bends', () => {
    it('ignores bends the router moved but flags hand-placed bends the user moved', () => {
        const flowService = TestBed.inject(FlowService);
        const savedFlowState = TestBed.inject(SavedFlowStateService);

        savedFlowState.setSavedFlow({ nodes: [], connections: [connection([{ x: 1, y: 1 }], false)] });
        flowService.setFlow({ nodes: [], connections: [connection([{ x: 9, y: 9 }], false)] });
        expect(savedFlowState.hasUnsavedChanges()).toBe(false);

        savedFlowState.setSavedFlow({ nodes: [], connections: [connection([{ x: 1, y: 1 }], true)] });
        flowService.setFlow({ nodes: [], connections: [connection([{ x: 9, y: 9 }], true)] });
        expect(savedFlowState.hasUnsavedChanges()).toBe(true);
    });
});
