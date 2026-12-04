import { Type } from '@angular/core';
import { ComponentFixture } from '@angular/core/testing';
import { NodeType } from '@shared/models';

import { ClassificationDecisionTableNodeModel, DecisionTableNodeModel } from '../../core/models/node.model';
import { FieldChange } from '../../utils/diff';
import { ClassificationDecisionTableNodePanelComponent } from './classification-decision-table-node-panel/classification-decision-table-node-panel.component';
import { DecisionTableNodePanelComponent } from './decision-table-node-panel/decision-table-node-panel.component';
import { liveNodeOfType, openPanelOnChangesTab } from './node-panel-diff.testing';

// A group only the canvas has is shown in the version preview's grid; saving the panel must not write it.

/** A group only the canvas has, as the diff compares it. */
const REMOVED_GROUP: FieldChange = {
    path: 'condition_groups[name=gone]',
    field: 'condition_groups[]',
    status: 'deleted',
    current: { position: 2, expression: 'x < 0', manipulation: null, next_node: 'uuid:task' },
    version: null,
};

let fixture: ComponentFixture<DecisionTableNodePanelComponent | ClassificationDecisionTableNodePanelComponent>;

// jsdom has no ResizeObserver; the grids only need it to exist.
beforeEach(() =>
    vi.stubGlobal(
        'ResizeObserver',
        class {
            observe(): void {}
            unobserve(): void {}
            disconnect(): void {}
        }
    )
);
afterEach(() => {
    fixture?.destroy();
    vi.unstubAllGlobals();
});

describe('Decision table panels on the Changes tab of a version preview', () => {
    it.each<{
        type: NodeType.TABLE | NodeType.CLASSIFICATION_TABLE;
        component: Type<DecisionTableNodePanelComponent | ClassificationDecisionTableNodePanelComponent>;
        groupName: string;
    }>([
        { type: NodeType.TABLE, component: DecisionTableNodePanelComponent, groupName: 'yes' },
        {
            type: NodeType.CLASSIFICATION_TABLE,
            component: ClassificationDecisionTableNodePanelComponent,
            groupName: 'route',
        },
    ])('$type: never saves a group only the canvas has', ({ type, component, groupName }) => {
        fixture = openPanelOnChangesTab(component, liveNodeOfType(type), [REMOVED_GROUP]);
        fixture.detectChanges();

        const saved = fixture.componentInstance.createUpdatedNode() as
            | DecisionTableNodeModel
            | ClassificationDecisionTableNodeModel;
        expect(saved.data.table.condition_groups.map((group) => group.group_name)).toEqual([groupName]);
    });
});
