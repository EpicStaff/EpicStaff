import { signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { ActionCode, ResourceCode } from '@shared/models';

import { AgentDefinition } from '../../../../../features/agent-definitions/models/agent-definition.model';
import { PermissionsService } from '../../../../../services/auth/permissions.service';
import { ChatAgent } from '../../../models/chat-agent.model';
import { ChatsService } from '../../../services/chats.service';
import { ConsoleService } from '../../../services/console.service';
import { ChatsSidebarItemComponent } from './chats-sidebar-item.component';

function chatAgent(entityActions: ActionCode[] | undefined): ChatAgent {
    return {
        agent: { id: 3, name: 'Receptionist', entity_actions_allowed: entityActions } as AgentDefinition,
        realtime: {
            agent_definition: 3,
            openai_config: 1,
            elevenlabs_config: null,
            gemini_config: null,
            voice: 'alloy',
            wake_word: null,
            stop_prompt: null,
            language: null,
            voice_recognition_prompt: null,
        },
    };
}

/** `roleCan` is the role's Agents:Update; the agent's own actions decide where it carries them. */
function render(entityActions: ActionCode[] | undefined, roleCan: boolean): HTMLElement {
    TestBed.configureTestingModule({
        providers: [
            { provide: ChatsService, useValue: { selectedChatAgent$: signal(null) } },
            { provide: ConsoleService, useValue: {} },
            {
                provide: PermissionsService,
                useValue: {
                    can: (resource: ResourceCode, action: ActionCode) =>
                        resource === ResourceCode.Agents && action === ActionCode.Update && roleCan,
                },
            },
        ],
    });
    const fixture = TestBed.createComponent(ChatsSidebarItemComponent);
    fixture.componentRef.setInput('chatAgent', chatAgent(entityActions));
    fixture.detectChanges();
    return fixture.nativeElement as HTMLElement;
}

// jsdom has no ResizeObserver; the title's overflow tooltip only needs it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

describe('ChatsSidebarItemComponent agent settings', () => {
    beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
    afterEach(() => vi.unstubAllGlobals());

    // The settings dialog saves the agent's realtime settings, which follow the agent: Edit on it.
    it.each<[string, ActionCode[] | undefined, boolean, boolean]>([
        ['the agent allows Edit, the role does not', [ActionCode.Read, ActionCode.Update], false, true],
        ['the agent allows only View, the role allows Edit', [ActionCode.Read], true, false],
        ['the agent came without its actions: the role decides', undefined, true, true],
    ])('are offered when %s', (_case, entityActions, roleCan, offered) => {
        const host = render(entityActions, roleCan);

        expect(host.querySelector('[aria-label="Agent settings: Receptionist"]') !== null).toBe(offered);
    });
});
