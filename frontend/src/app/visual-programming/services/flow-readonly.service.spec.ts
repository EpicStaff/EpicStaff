import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { ActionCode, NodeType, ResourceCode } from '@shared/models';
import { SecretsStorageService } from '@shared/services';

import { ToastService } from '../../services/notifications';
import { NodeModel } from '../core/models/node.model';
import { FLOW_EDITOR_PREVIEW } from '../core/providers/flow-editor-preview.token';
import {
    FLOW_ACTIONS_USE_WITHOUT_UPDATE,
    FLOW_ACTIONS_WITH_USE,
    FLOW_ACTIONS_WITHOUT_USE,
    grantPermissions,
} from '../utils/testing/permissions.fixture';
import {
    FlowReadOnlyService,
    HUMAN_APPROVAL_NODES_NEED_USE_MESSAGE,
    TRIGGER_NODES_NEED_USE_MESSAGE,
} from './flow-readonly.service';
import { VisibleReferencesStore } from './visible-references.store';

/** The real PermissionsService, holding exactly these actions. */
function serviceFor(isPreview: boolean, actions: Partial<Record<ResourceCode, ActionCode[]>>): FlowReadOnlyService {
    TestBed.configureTestingModule({
        providers: [provideHttpClient(), { provide: FLOW_EDITOR_PREVIEW, useValue: isPreview }],
    });
    grantPermissions(actions);
    return TestBed.inject(FlowReadOnlyService);
}

describe('FlowReadOnlyService', () => {
    it.each([
        {
            user: 'may update and run flows and view members',
            isPreview: false,
            flowActions: FLOW_ACTIONS_WITH_USE,
            canViewMembers: true,
            triggerReadOnly: false,
            otherReadOnly: false,
            approversChangeable: true,
        },
        {
            user: 'may update and run flows but not view members',
            isPreview: false,
            flowActions: FLOW_ACTIONS_WITH_USE,
            canViewMembers: false,
            triggerReadOnly: false,
            otherReadOnly: false,
            approversChangeable: false,
        },
        {
            user: 'may update but not run flows',
            isPreview: false,
            flowActions: FLOW_ACTIONS_WITHOUT_USE,
            canViewMembers: true,
            triggerReadOnly: true,
            otherReadOnly: false,
            approversChangeable: false,
        },
        {
            user: 'may run but not update flows',
            isPreview: false,
            flowActions: FLOW_ACTIONS_USE_WITHOUT_UPDATE,
            canViewMembers: true,
            triggerReadOnly: true,
            otherReadOnly: true,
            approversChangeable: false,
        },
        {
            user: 'may update and run flows, in a version preview',
            isPreview: true,
            flowActions: FLOW_ACTIONS_WITH_USE,
            canViewMembers: true,
            triggerReadOnly: true,
            otherReadOnly: true,
            approversChangeable: false,
        },
    ])(
        'for a user who $user: trigger nodes read-only $triggerReadOnly, other nodes $otherReadOnly, approvers changeable $approversChangeable',
        ({ isPreview, flowActions, canViewMembers, triggerReadOnly, otherReadOnly, approversChangeable }) => {
            const service = serviceFor(isPreview, {
                [ResourceCode.Flows]: flowActions,
                [ResourceCode.Memberships]: canViewMembers ? [ActionCode.Read] : [],
            });

            expect(service.isReadOnly()).toBe(otherReadOnly);
            expect(service.canEditTriggerNodes()).toBe(!triggerReadOnly);
            expect(service.canChangeApprovers()).toBe(approversChangeable);
            expect(
                [NodeType.WEBHOOK_TRIGGER, NodeType.TELEGRAM_TRIGGER, NodeType.SCHEDULE_TRIGGER].map((type) =>
                    service.isNodeTypeReadOnly(type)
                )
            ).toEqual([triggerReadOnly, triggerReadOnly, triggerReadOnly]);
            expect(
                [NodeType.START, NodeType.PYTHON, NodeType.END].map((type) => service.isNodeTypeReadOnly(type))
            ).toEqual([otherReadOnly, otherReadOnly, otherReadOnly]);
        }
    );

    describe('the open flow', () => {
        /** The real PermissionsService holding exactly `roleActions` on flows, with `openFlowActions` on the open flow. */
        function serviceForOpenFlow(
            roleActions: ActionCode[],
            openFlowActions: ActionCode[] | undefined,
            memberActions: ActionCode[] = []
        ): FlowReadOnlyService {
            TestBed.configureTestingModule({
                providers: [provideHttpClient(), { provide: FLOW_EDITOR_PREVIEW, useValue: false }],
            });
            grantPermissions({ [ResourceCode.Flows]: roleActions, [ResourceCode.Memberships]: memberActions });
            const service = TestBed.inject(FlowReadOnlyService);
            service.bindOpenFlow(signal({ entity_actions_allowed: openFlowActions }));
            return service;
        }

        it.each([
            { flow: 'allows only View', role: FLOW_ACTIONS_WITH_USE, open: [ActionCode.Read], readOnly: true },
            {
                flow: 'allows Edit while the role does not',
                role: [ActionCode.Read],
                open: [ActionCode.Read, ActionCode.Update],
                readOnly: false,
            },
            { flow: 'says nothing (the role decides)', role: [ActionCode.Read], open: undefined, readOnly: true },
        ])('is read-only when the open flow $flow: $readOnly', ({ role, open, readOnly }) => {
            expect(serviceForOpenFlow(role, open).isReadOnly()).toBe(readOnly);
        });

        it.each([
            { flow: 'allows Edit and Run', open: [ActionCode.Read, ActionCode.Update, ActionCode.Use], canEdit: true },
            { flow: 'allows Edit but not Run', open: [ActionCode.Read, ActionCode.Update], canEdit: false },
        ])('trigger nodes may be changed when the open flow $flow: $canEdit', ({ open, canEdit }) => {
            // The role grants every flow action: only the open flow's own actions count.
            const service = serviceForOpenFlow(FLOW_ACTIONS_WITH_USE, open);

            expect(service.canEditTriggerNodes()).toBe(canEdit);
            expect(service.isNodeTypeReadOnly(NodeType.WEBHOOK_TRIGGER)).toBe(!canEdit);
        });

        it.each([
            {
                // The role's Flows:Use comes from Run on another flow; this flow gives Edit only.
                flow: 'allows Edit but not Run, while the role has Run',
                role: FLOW_ACTIONS_WITH_USE,
                open: [ActionCode.Read, ActionCode.Update],
                canChange: false,
                missing: 'flows-use',
            },
            {
                flow: 'allows Edit and Run, while the role does not have Run',
                role: FLOW_ACTIONS_WITHOUT_USE,
                open: [ActionCode.Read, ActionCode.Update, ActionCode.Use],
                canChange: true,
                missing: null,
            },
        ])('approvers may be changed when the open flow $flow: $canChange', ({ role, open, canChange, missing }) => {
            const service = serviceForOpenFlow(role, open, [ActionCode.Read]);

            expect(service.canChangeApprovers()).toBe(canChange);
            expect(service.approversMissingPermission()).toBe(missing);
            expect(service.canCreateNodeType(NodeType.HUMAN_APPROVAL)).toBe(canChange);
        });

        it.each([NodeType.FILE_EXTRACTOR, NodeType.AUDIO_TO_TEXT])(
            'a %s node is editable without any Files permission',
            (type) => {
                expect(serviceForOpenFlow([], FLOW_ACTIONS_WITH_USE).isNodeTypeReadOnly(type)).toBe(false);
            }
        );
    });

    describe('Python code that reads secrets', () => {
        const USABLE_SECRET_IDS = new Set([7]);

        it.each([
            { secretIds: [7], locked: false },
            { secretIds: [7, 8], locked: true },
            { secretIds: [8], locked: true },
            { secretIds: [], locked: false },
            // A secret the user can't see reads as null.
            { secretIds: [7, null], locked: true },
        ])('is locked for secret ids $secretIds when only secret 7 may be used: $locked', ({ secretIds, locked }) => {
            TestBed.configureTestingModule({
                providers: [
                    provideHttpClient(),
                    { provide: FLOW_EDITOR_PREVIEW, useValue: false },
                    {
                        provide: SecretsStorageService,
                        useValue: { canUseSecret: (secretId: number) => USABLE_SECRET_IDS.has(secretId) },
                    },
                ],
            });
            grantPermissions({ [ResourceCode.Flows]: FLOW_ACTIONS_WITH_USE });

            expect(TestBed.inject(FlowReadOnlyService).isSecretCodeLocked(secretIds)).toBe(locked);
        });
    });

    describe('nodes referencing items the user cannot see', () => {
        // What the canvas loaded: agent 2, flow 5 and collection 8 are visible; 9 of each kind is not listed.
        const LISTED = { agents: [2], flows: [5], collections: [8] };

        /** The service with the real store; `listsLoaded: false` leaves the list requests unanswered. */
        function serviceWithLists(listsLoaded: boolean): FlowReadOnlyService {
            TestBed.configureTestingModule({
                providers: [
                    provideHttpClient(),
                    provideHttpClientTesting(),
                    { provide: FLOW_EDITOR_PREVIEW, useValue: false },
                    { provide: SecretsStorageService, useValue: { canUseSecret: () => true } },
                ],
            });
            TestBed.inject(VisibleReferencesStore).load();
            if (listsLoaded) {
                const http = TestBed.inject(HttpTestingController);
                const results = (ids: number[], idField = 'id') => ({
                    count: ids.length,
                    next: null,
                    previous: null,
                    results: ids.map((id) => ({ [idField]: id })),
                });
                http.expectOne((request) => request.url.endsWith('/agent-definitions/')).flush(results(LISTED.agents));
                http.expectOne((request) => request.url.endsWith('/graph-light/')).flush(results(LISTED.flows));
                http.expectOne((request) => request.url.endsWith('/source-collections/')).flush(
                    results(LISTED.collections, 'collection_id')
                );
            }
            return TestBed.inject(FlowReadOnlyService);
        }

        const subflowNode = (flowId: number, flowName?: string): NodeModel =>
            ({
                type: NodeType.SUBGRAPH,
                data: { id: flowId },
                ...(flowName ? { referenceNames: { subgraph: flowName } } : {}),
            }) as unknown as NodeModel;
        const agentNode = (
            agentId: number,
            agentName?: string,
            knowledge: { collection: number; reference_names?: { collection: string } }[] = []
        ): NodeModel =>
            ({
                type: NodeType.AGENT,
                data: {
                    agent_definition: agentId,
                    inline_surface: { python_tools: [], mcp_tools: [], storage_items: [], knowledge },
                },
                ...(agentName ? { referenceNames: { agent_definition: agentName } } : {}),
            }) as unknown as NodeModel;
        const retrieverNode = (collectionId: number, collectionName?: string): NodeModel =>
            ({
                type: NodeType.KNOWLEDGE_RETRIEVER,
                data: { source_collection: collectionId },
                ...(collectionName ? { referenceNames: { source_collection: collectionName } } : {}),
            }) as unknown as NodeModel;

        it.each([
            // A node made in this session (an extracted subflow, an agent created after the canvas opened) has no names.
            { node: 'a subflow made by extract, its flow not listed', make: () => subflowNode(42), locked: false },
            {
                node: 'a loaded subflow named, its flow not listed',
                make: () => subflowNode(9, 'Payroll'),
                locked: true,
            },
            { node: 'a loaded subflow named, its flow listed', make: () => subflowNode(5, 'Reports'), locked: false },
            { node: 'an agent node with an unnamed new agent', make: () => agentNode(43), locked: false },
            { node: 'an agent node naming an unlisted agent', make: () => agentNode(9, 'Payroll'), locked: true },
            {
                node: 'an agent node with an inline collection named and unlisted',
                make: () => agentNode(2, 'Researcher', [{ collection: 9, reference_names: { collection: 'HR' } }]),
                locked: true,
            },
            {
                node: 'an agent node with an inline collection added in this session',
                make: () => agentNode(2, 'Researcher', [{ collection: 44 }]),
                locked: false,
            },
            { node: 'a retriever naming an unlisted collection', make: () => retrieverNode(9, 'HR'), locked: true },
            { node: 'a retriever with a new collection', make: () => retrieverNode(45), locked: false },
        ])('$node: may not be copied or moved: $locked', ({ make, locked }) => {
            const service = serviceWithLists(true);

            expect([service.holdsHiddenReference(make()), service.isNodeMoveLocked(make())]).toEqual([locked, locked]);
        });

        it('locks nothing while the lists are not loaded: the backend refuses a hidden reference on save', () => {
            const service = serviceWithLists(false);

            expect(
                [subflowNode(9, 'Payroll'), agentNode(9, 'Payroll'), retrieverNode(9, 'HR')].map((node) =>
                    service.isNodeMoveLocked(node)
                )
            ).toEqual([false, false, false]);
        });
    });

    describe('creating a node', () => {
        /** Asks to create a node of `type`; returns whether it may be created and the toasts shown when it may not. */
        function tryCreate(
            type: NodeType,
            actions: Partial<Record<ResourceCode, ActionCode[]>>
        ): { allowed: boolean; toasts: unknown[] } {
            const service = serviceFor(false, actions);
            const info = vi.spyOn(TestBed.inject(ToastService), 'info').mockImplementation(() => undefined);
            const allowed = service.canCreateNodeType(type);
            if (!allowed) service.notifyNodeCreationBlocked(type);
            return { allowed, toasts: info.mock.calls.map(([message]) => message) };
        }

        it.each([
            {
                case: 'a Human approval node without Flows:Use',
                type: NodeType.HUMAN_APPROVAL,
                actions: { [ResourceCode.Flows]: FLOW_ACTIONS_WITHOUT_USE },
                allowed: false,
                toast: HUMAN_APPROVAL_NODES_NEED_USE_MESSAGE,
            },
            {
                case: 'a Human approval node with Flows:Use and Members:Read',
                type: NodeType.HUMAN_APPROVAL,
                actions: { [ResourceCode.Flows]: FLOW_ACTIONS_WITH_USE, [ResourceCode.Memberships]: [ActionCode.Read] },
                allowed: true,
                toast: null,
            },
            {
                case: 'a trigger node without Flows:Use',
                type: NodeType.WEBHOOK_TRIGGER,
                actions: { [ResourceCode.Flows]: FLOW_ACTIONS_WITHOUT_USE },
                allowed: false,
                toast: TRIGGER_NODES_NEED_USE_MESSAGE,
            },
            {
                // A file node works on the flow's own files, so it needs no Files permission.
                case: 'a file node without any Files permission',
                type: NodeType.FILE_EXTRACTOR,
                actions: { [ResourceCode.Flows]: FLOW_ACTIONS_WITH_USE },
                allowed: true,
                toast: null,
            },
            {
                case: 'a Python node with Flows:Update only',
                type: NodeType.PYTHON,
                actions: { [ResourceCode.Flows]: FLOW_ACTIONS_WITHOUT_USE },
                allowed: true,
                toast: null,
            },
        ])('$case: allowed $allowed, with the matching reason when refused', ({ type, actions, allowed, toast }) => {
            const outcome = tryCreate(type, actions);

            expect(outcome.allowed).toBe(allowed);
            expect(outcome.toasts).toEqual(toast === null ? [] : [toast]);
        });

        it('refuses a Human approval node in a read-only flow with the read-only reason, not the Use one', () => {
            const outcome = tryCreate(NodeType.HUMAN_APPROVAL, {
                [ResourceCode.Flows]: FLOW_ACTIONS_USE_WITHOUT_UPDATE,
            });

            expect(outcome.allowed).toBe(false);
            expect(outcome.toasts).toHaveLength(1);
            expect(outcome.toasts[0]).not.toBe(HUMAN_APPROVAL_NODES_NEED_USE_MESSAGE);
            expect(outcome.toasts[0]).toMatch(/read-only/i);
        });
    });
});
