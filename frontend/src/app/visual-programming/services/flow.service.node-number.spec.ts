import { TestBed } from '@angular/core/testing';
import { NodeType } from '@shared/models';

import { FlowModel } from '../core/models/flow.model';
import { NodeModel } from '../core/models/node.model';
import { FlowService } from './flow.service';

function flowNumbered(...nodeNumbers: (number | undefined)[]): FlowModel {
    const nodes = nodeNumbers.map(
        (nodeNumber, index) => ({ id: `node-${index}`, type: NodeType.PYTHON, nodeNumber }) as NodeModel
    );
    return { nodes, connections: [], storageFilePermissions: [] };
}

describe('FlowService node numbers', () => {
    let flowService: FlowService;

    beforeEach(() => {
        flowService = TestBed.inject(FlowService);
    });

    it.each([
        {
            situation: 'the graph counter is above every number on the canvas',
            floor: 12,
            numbers: [1, 5],
            expected: 13,
        },
        {
            situation: 'the highest number on the canvas is above the graph counter',
            floor: 12,
            numbers: [3, 20],
            expected: 21,
        },
        { situation: 'an empty canvas of a graph that never issued a number', floor: 0, numbers: [], expected: 1 },
        { situation: 'some nodes have no number', floor: 0, numbers: [undefined, 4, undefined], expected: 5 },
    ])('issues the next number when $situation', ({ floor, numbers, expected }) => {
        flowService.setFlow(flowNumbered(...numbers));
        flowService.setNodeNumberFloor(floor);

        expect(flowService.getNextNodeNumber()).toBe(expected);
        expect(flowService.getNextNodeNumber()).toBe(expected + 1);
    });

    it('keeps the graph counter when the canvas is replaced (undo, save, reload)', () => {
        flowService.setNodeNumberFloor(12);
        flowService.setFlow(flowNumbered(2));

        expect(flowService.getNextNodeNumber()).toBe(13);
    });

    it('takes a lower counter from the next loaded graph', () => {
        flowService.setNodeNumberFloor(12);
        flowService.setFlow(flowNumbered(1));
        flowService.setNodeNumberFloor(3);

        expect(flowService.getNextNodeNumber()).toBe(4);
    });
});
