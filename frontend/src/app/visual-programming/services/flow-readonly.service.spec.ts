import { provideHttpClient } from '@angular/common/http';
import { TestBed } from '@angular/core/testing';
import { ActionCode, NodeType, ResourceCode } from '@shared/models';

import { ToastService } from '../../services/notifications';
import { FLOW_EDITOR_PREVIEW } from '../core/providers/flow-editor-preview.token';
import {
    FLOW_ACTIONS_USE_WITHOUT_UPDATE,
    FLOW_ACTIONS_WITH_USE,
    FLOW_ACTIONS_WITHOUT_USE,
    grantPermissions,
} from '../utils/testing/permissions.fixture';
import {
    FILE_NODES_NEED_FILES_READ_MESSAGE,
    FlowReadOnlyService,
    HUMAN_APPROVAL_NODES_NEED_USE_MESSAGE,
    TRIGGER_NODES_NEED_USE_MESSAGE,
} from './flow-readonly.service';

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

    it.each([
        { files: [ActionCode.Create], secrets: [ActionCode.Read], locked: true },
        { files: [ActionCode.Read], secrets: [ActionCode.Use], locked: false },
    ])(
        'with Files $files and Secrets $secrets, file nodes and Python code reading secrets are locked: $locked',
        ({ files, secrets, locked }) => {
            const service = serviceFor(false, {
                [ResourceCode.Flows]: FLOW_ACTIONS_WITH_USE,
                [ResourceCode.Files]: files,
                [ResourceCode.Secrets]: secrets,
            });

            expect(service.isNodeTypeReadOnly(NodeType.FILE_EXTRACTOR)).toBe(locked);
            expect(service.isNodeTypeReadOnly(NodeType.AUDIO_TO_TEXT)).toBe(locked);
            expect(service.isSecretCodeLocked([7])).toBe(locked);
            expect(service.isSecretCodeLocked([])).toBe(false);
            expect(service.isNodeTypeReadOnly(NodeType.PYTHON)).toBe(false);
        }
    );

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
                case: 'a file node without Files:Read',
                type: NodeType.FILE_EXTRACTOR,
                actions: { [ResourceCode.Flows]: FLOW_ACTIONS_WITH_USE, [ResourceCode.Files]: [ActionCode.Create] },
                allowed: false,
                toast: FILE_NODES_NEED_FILES_READ_MESSAGE,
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
