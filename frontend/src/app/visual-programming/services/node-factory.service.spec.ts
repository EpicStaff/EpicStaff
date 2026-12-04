import { TestBed } from '@angular/core/testing';
import { NodeType } from '@shared/models';

import { NodeModel, ScheduleTriggerNodeModel } from '../core/models/node.model';
import { ScheduleTriggerNodeData } from '../core/models/schedule-trigger.model';
import { FlowService } from './flow.service';
import { NodeFactoryService } from './node-factory.service';

describe('NodeFactoryService', () => {
    let factory: NodeFactoryService;

    beforeEach(() => {
        const flowService = TestBed.inject(FlowService);
        flowService.setFlow({
            nodes: [
                {
                    id: 'existing',
                    type: NodeType.PYTHON,
                    nodeNumber: 4,
                    position: { x: 900, y: 900 },
                    size: { width: 200, height: 100 },
                } as NodeModel,
            ],
            connections: [],
        });
        flowService.setNodeNumberFloor(4);
        factory = TestBed.inject(NodeFactoryService);
    });

    it('creates a node with no file access, the next number and its own uuid, even when the overrides carry one', () => {
        const note = factory.createNode(NodeType.NOTE, { nodeUuid: 'copied-node-uuid' });
        const python = factory.createNode(NodeType.PYTHON);

        expect(python.storageGrants).toEqual({ read: false, write: false, delete: false });
        expect(python.nodeNumber).toBe(5);
        expect(note.nodeNumber).toBeUndefined();
        expect(note.nodeUuid).toEqual(expect.any(String));
        expect(note.nodeUuid).not.toBe('copied-node-uuid');
        expect(python.nodeUuid).not.toBe(note.nodeUuid);
    });

    it('creates a schedule trigger switched off, as a one-time run at the next half hour', () => {
        vi.useFakeTimers();
        vi.setSystemTime(new Date(2026, 9, 23, 12, 41, 7));

        const created = factory.createNode(NodeType.SCHEDULE_TRIGGER) as ScheduleTriggerNodeModel;
        vi.useRealTimers();

        expect(created.data.isActive).toBe(false);
        expect(created.data.runMode).toBe('once');
        expect(created.data.startDateTime).toBe('2026-10-23T13:00:00');
    });

    it.each([NodeType.START, NodeType.END])('gives a new %s node no number and does not use one up', (type) => {
        expect(factory.createNode(type).nodeNumber).toBeUndefined();

        expect(factory.createNode(NodeType.TASK).nodeNumber).toBe(5);
    });

    it('keeps the schedule data and name passed in overrides', () => {
        const givenData: ScheduleTriggerNodeData = {
            isActive: true,
            runMode: 'repeat',
            startDateTime: '2026-07-01T12:00:00',
            intervalEvery: 1,
            intervalUnit: 'hours',
            weekdays: [],
            endType: 'never',
            endDateTime: null,
            maxRuns: null,
            timezone: 'Europe/Kyiv',
        };

        const created = factory.createNode(NodeType.SCHEDULE_TRIGGER, {
            node_name: 'Nightly import',
            data: givenData,
        }) as ScheduleTriggerNodeModel;

        expect(created.node_name).toBe('Nightly import');
        expect(created.data.startDateTime).toBe('2026-07-01T12:00:00');
        expect(created.data.runMode).toBe('repeat');
        expect(created.data.isActive).toBe(true);
    });
});
