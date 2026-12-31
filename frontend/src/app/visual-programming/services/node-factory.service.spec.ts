import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { CustomPythonCode, GetMeResponse, NodeType } from '@shared/models';
import { BinnedModelConfigsService } from '@shared/services';

import { ProfileService } from '../../services/auth/profile.service';
import { API_URL, memberOf, ORGANIZATION_A } from '../../services/auth/testing/current-user-fixtures';
import { ConfigService } from '../../services/config';
import { DEFAULT_NODE_DATA } from '../core/constants/default-node-data';
import {
    ClassificationDecisionTableNodeModel,
    NodeModel,
    PythonNodeModel,
    ScheduleTriggerNodeModel,
} from '../core/models/node.model';
import { ScheduleTriggerNodeData } from '../core/models/schedule-trigger.model';
import { FlowService } from './flow.service';
import { FlowViewOverrideService } from './flow-view-override.service';
import { NodeFactoryService } from './node-factory.service';

/**
 * Signs in a member whose own code for new Python nodes is `pythonTemplate` (`null`: none); replaces the testing module
 * before anything reads the profile.
 */
function signIn(pythonTemplate: string | null = null): void {
    const user = memberOf(ORGANIZATION_A);
    const signedIn: GetMeResponse = {
        ...user,
        preferences: { ...user.preferences, code: { ...user.preferences.code, python_template: pythonTemplate } },
    };
    TestBed.resetTestingModule();
    TestBed.configureTestingModule({
        providers: [
            provideHttpClient(),
            provideHttpClientTesting(),
            { provide: ConfigService, useValue: { apiUrl: API_URL } as unknown as ConfigService },
            { provide: ProfileService, useValue: { currentUserSignal: signal(signedIn) } },
        ],
    });
}

/** Opens flow 5 with the signed-in user's own zone for its new schedule triggers. */
function openFlowWithScheduleZone(zone: string): void {
    TestBed.inject(FlowViewOverrideService).load(5);
    TestBed.inject(HttpTestingController)
        .expectOne({ method: 'GET', url: '/api/graphs/5/my-view-settings/' })
        .flush({ settings: { default_timezone: zone } });
}

function createScheduleTrigger(overrides?: Partial<NodeModel>): ScheduleTriggerNodeModel {
    return TestBed.inject(NodeFactoryService).createNode(
        NodeType.SCHEDULE_TRIGGER,
        overrides
    ) as ScheduleTriggerNodeModel;
}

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

    it("runs in the flow's own zone", () => {
        signIn();
        openFlowWithScheduleZone('America/New_York');

        expect(createScheduleTrigger().data.timezone).toBe('America/New_York');
    });

    it("keeps the zone of a trigger it copies, whatever the flow's zone", () => {
        signIn();
        openFlowWithScheduleZone('America/New_York');
        const copied: ScheduleTriggerNodeData = {
            ...(DEFAULT_NODE_DATA[NodeType.SCHEDULE_TRIGGER]!() as ScheduleTriggerNodeData),
            timezone: 'Europe/Kyiv',
        };

        expect(createScheduleTrigger({ data: copied }).data.timezone).toBe('Europe/Kyiv');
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

describe('NodeFactoryService classification decision table', () => {
    // The server refuses a new table that follows a binned default.
    it.each([
        { orgDefault: 'live', binnedIds: [], follows: true },
        { orgDefault: 'binned', binnedIds: [6], follows: false },
    ])("starts on the organization's $orgDefault default: $follows", ({ binnedIds, follows }) => {
        signIn();
        TestBed.inject(BinnedModelConfigsService).add(
            'llm',
            binnedIds.map((id) => ({ id, name: 'Old chat' }))
        );
        const factory = TestBed.inject(NodeFactoryService);
        let created!: ClassificationDecisionTableNodeModel;

        factory.whenReadyToCreate(NodeType.CLASSIFICATION_TABLE).subscribe((defaults) => {
            created = factory.createNode(
                NodeType.CLASSIFICATION_TABLE,
                undefined,
                defaults
            ) as ClassificationDecisionTableNodeModel;
        });
        TestBed.inject(HttpTestingController).expectOne('/api/default-models/').flush({
            id: 1,
            agent_llm_config: null,
            flow_assistant_llm_config: null,
            cdt_llm_config: 6,
            embedding_config: null,
        });

        expect(created.data.table).toMatchObject({ default_llm_config: null, use_default_llm_config: follows });
    });
});

describe('NodeFactoryService python code', () => {
    function createPythonNode(overrides?: Partial<NodeModel>): PythonNodeModel {
        return TestBed.inject(NodeFactoryService).createNode(NodeType.PYTHON, overrides) as PythonNodeModel;
    }

    it('starts a new python node with my template and an Input List row for each of its parameters', () => {
        signIn('def main(payload, retries: int = 3, **kwargs):\n    return payload\n');

        const created = createPythonNode();

        expect(created.data.code).toBe('def main(payload, retries: int = 3, **kwargs):\n    return payload\n');
        expect(created.data.entrypoint).toBe('main');
        expect(created.input_map).toEqual({ payload: 'variables.', retries: 'variables.' });
    });

    it('starts a new python node with the app code and no inputs when I have no template', () => {
        signIn(null);

        const created = createPythonNode();

        expect(created.data.code).toBe('def main():\n    return\n');
        expect(created.input_map).toEqual({});
    });

    it('keeps the code and inputs of a node created from given data, whatever my template', () => {
        signIn('def main(payload):\n    return payload\n');
        const given: CustomPythonCode = {
            name: 'Parse order',
            code: 'def main(order):\n    return order\n',
            entrypoint: 'main',
        };

        const withInputs = createPythonNode({ data: given, input_map: { order: 'variables.order' } });
        const withoutInputs = createPythonNode({ data: given });

        expect(withInputs.data.code).toBe('def main(order):\n    return order\n');
        expect(withInputs.input_map).toEqual({ order: 'variables.order' });
        expect(withoutInputs.input_map).toEqual({});
    });
});
