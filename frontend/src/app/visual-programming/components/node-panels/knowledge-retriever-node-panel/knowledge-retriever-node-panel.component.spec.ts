import { NodeType } from '@shared/models';

import { KnowledgeRetrieverNodeModel } from '../../../core/models/node.model';
import { FLOW_EDITOR_PREVIEW } from '../../../core/providers/flow-editor-preview.token';
import { liveNodeOfType, openPanelOnChangesTab } from '../node-panel-diff.testing';
import { KnowledgeRetrieverNodePanelComponent } from './knowledge-retriever-node-panel.component';

describe('KnowledgeRetrieverNodePanelComponent "Continue if search fails"', () => {
    it.each([
        { layout: 'narrow', expanded: false },
        { layout: 'widened', expanded: true },
    ])('turns on and saves with the node ($layout)', ({ expanded }) => {
        const node = liveNodeOfType(NodeType.KNOWLEDGE_RETRIEVER) as KnowledgeRetrieverNodeModel;
        const fixture = openPanelOnChangesTab(
            KnowledgeRetrieverNodePanelComponent,
            { ...node, data: { ...node.data, continue_on_search_error: false } },
            [],
            { onChangesTab: false, expanded },
            [{ provide: FLOW_EDITOR_PREVIEW, useValue: false }]
        );
        const toggle = (fixture.nativeElement as HTMLElement).querySelector<HTMLInputElement>(
            'input[aria-label="Continue if search fails"]'
        )!;
        expect(toggle.checked).toBe(false);

        toggle.click();
        fixture.detectChanges();

        expect(toggle.checked).toBe(true);
        expect(fixture.componentInstance.onSaveSilently()?.data.continue_on_search_error).toBe(true);
    });
});
