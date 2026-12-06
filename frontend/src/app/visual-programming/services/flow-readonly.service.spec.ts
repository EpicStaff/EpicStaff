import { provideHttpClient } from '@angular/common/http';
import { TestBed } from '@angular/core/testing';
import { ActionCode, NodeType, ResourceCode } from '@shared/models';

import { FLOW_EDITOR_PREVIEW } from '../core/providers/flow-editor-preview.token';
import {
    FLOW_ACTIONS_USE_WITHOUT_UPDATE,
    FLOW_ACTIONS_WITH_USE,
    FLOW_ACTIONS_WITHOUT_USE,
    grantPermissions,
} from '../utils/testing/permissions.fixture';
import { FlowReadOnlyService } from './flow-readonly.service';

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
            user: 'may update and run flows',
            isPreview: false,
            flowActions: FLOW_ACTIONS_WITH_USE,
            triggerReadOnly: false,
            otherReadOnly: false,
        },
        {
            user: 'may update but not run flows',
            isPreview: false,
            flowActions: FLOW_ACTIONS_WITHOUT_USE,
            triggerReadOnly: true,
            otherReadOnly: false,
        },
        {
            user: 'may run but not update flows',
            isPreview: false,
            flowActions: FLOW_ACTIONS_USE_WITHOUT_UPDATE,
            triggerReadOnly: true,
            otherReadOnly: true,
        },
        {
            user: 'may update and run flows, in a version preview',
            isPreview: true,
            flowActions: FLOW_ACTIONS_WITH_USE,
            triggerReadOnly: true,
            otherReadOnly: true,
        },
    ])(
        'for a user who $user: trigger nodes read-only $triggerReadOnly, other nodes $otherReadOnly',
        ({ isPreview, flowActions, triggerReadOnly, otherReadOnly }) => {
            const service = serviceFor(isPreview, { [ResourceCode.Flows]: flowActions });

            expect(service.isReadOnly()).toBe(otherReadOnly);
            expect(service.canEditTriggerNodes()).toBe(!triggerReadOnly);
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
});
