import { NO_ERRORS_SCHEMA } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { ActionCode, ResourceCode } from '@shared/models';
import { MarkdownComponent } from 'ngx-markdown';
import { MonacoEditorModule } from 'ngx-monaco-editor-v2';

import { PermissionsService } from '../../../../../../services/auth/permissions.service';
import { AgentDefinition } from '../../../../models/agent-definition.model';
import { DetailHeaderComponent } from '../detail-header/detail-header.component';
import { AgentDocPreviewComponent } from './agent-doc-preview.component';

function agent(entityActionsAllowed: ActionCode[] | undefined): AgentDefinition {
    return {
        id: 3,
        name: 'CV Processor',
        instruction_list: [],
        default_surfaces: [],
        entity_actions_allowed: entityActionsAllowed,
    } as unknown as AgentDefinition;
}

function editToggle(entityActionsAllowed: ActionCode[] | undefined, roleCanEditAgents: boolean): Element | null {
    TestBed.configureTestingModule({
        providers: [
            {
                provide: PermissionsService,
                useValue: {
                    can: (resource: ResourceCode, action: ActionCode) =>
                        roleCanEditAgents && resource === ResourceCode.Agents && action === ActionCode.Update,
                },
            },
        ],
    });
    // The header, editor and markdown renderer are not under test; the toggle is projected into the header. `<markdown>` has no dash, hence NO_ERRORS_SCHEMA.
    TestBed.overrideComponent(AgentDocPreviewComponent, {
        remove: { imports: [DetailHeaderComponent, MarkdownComponent, MonacoEditorModule] },
        add: { schemas: [NO_ERRORS_SCHEMA] },
    });
    const fixture = TestBed.createComponent(AgentDocPreviewComponent);
    fixture.componentRef.setInput('crumbs', []);
    fixture.componentRef.setInput('agent', agent(entityActionsAllowed));
    fixture.componentRef.setInput('instruction', { name: 'Tone', content: 'Be brief.' });
    fixture.detectChanges();
    return (fixture.nativeElement as HTMLElement).querySelector('[aria-label="View mode"]');
}

describe('AgentDocPreviewComponent edit toggle', () => {
    it.each<[string, ActionCode[] | undefined, boolean, boolean]>([
        [
            "offers Edit on an agent whose own actions allow it, though the role doesn't",
            [ActionCode.Read, ActionCode.Update],
            false,
            true,
        ],
        [
            "hides Edit on an agent whose own actions don't allow it, though the role does",
            [ActionCode.Read],
            true,
            false,
        ],
        ['asks the role about an agent loaded without its own actions: allowed', undefined, true, true],
        ['asks the role about an agent loaded without its own actions: denied', undefined, false, false],
    ])('%s', (_case, entityActionsAllowed, roleCanEditAgents, offered) => {
        expect(editToggle(entityActionsAllowed, roleCanEditAgents) !== null).toBe(offered);
    });
});
