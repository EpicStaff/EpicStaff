import { TestBed } from '@angular/core/testing';
import { NodeType } from '@shared/models';

import { NodeModel } from '../core/models/node.model';
import { SaveFieldError } from '../utils/save/bulk-save-errors';
import { NodeSaveErrorsStore } from './node-save-errors.store';

const nodeInstructions: SaveFieldError = {
    field: 'instructions',
    sentValue: 'Use {context._x}',
    messages: ['Refused.'],
};
const inputMap: SaveFieldError = { field: 'input_map', sentValue: { a: 'variables._x' }, messages: ['Bad path.'] };
const taskRow = (field: string): SaveFieldError => ({
    field,
    child: { list: 'tasks', key: 't-1', position: 0 },
    sentValue: 'Say {topic!r}',
    messages: [`${field} refused.`],
});
const promptRow = (field: string): SaveFieldError => ({
    field,
    child: { list: 'prompt_configs', key: 'classify', position: 0 },
    sentValue: 'Pull {context._x}',
    messages: [`${field} refused.`],
});

describe('NodeSaveErrorsStore', () => {
    it("shows a refused field's messages only while it holds what was sent, told apart from a child row of the same field", () => {
        const store = TestBed.inject(NodeSaveErrorsStore);
        const nodeField: SaveFieldError = {
            field: 'instructions',
            sentValue: 'Use {context._x}',
            messages: ['Refused.'],
        };
        const taskRow: SaveFieldError = {
            field: 'instructions',
            child: { list: 'tasks', key: 't-1', position: 0 },
            sentValue: 'Say {topic!r}',
            messages: ['Row refused.'],
        };
        store.setAll(new Map([['node-1', [nodeField, taskRow]]]));
        const row = { list: 'tasks', key: 't-1' };

        expect(store.fieldMessages('node-1', 'instructions', 'Use {context._x}')).toEqual(['Refused.']);
        expect(store.fieldMessages('node-1', 'instructions', 'Use {topic}')).toEqual([]);
        expect(store.fieldMessages('node-1', 'instructions', 'Say {topic!r}', row)).toEqual(['Row refused.']);
        expect(store.fieldMessages('node-1', 'instructions', 'Say {topic!r}')).toEqual([]);
        expect(store.fieldMessages('node-1', 'instructions', 'Say {topic!r}', { ...row, key: 't-2' })).toEqual([]);
    });

    it.each([
        [NodeType.TASK, [nodeInstructions, inputMap], [inputMap]],
        [NodeType.KNOWLEDGE_RETRIEVER, [{ ...nodeInstructions, field: 'query' }, inputMap], [inputMap]],
        [NodeType.AGENT, [taskRow('instructions'), taskRow('name'), inputMap], [taskRow('name'), inputMap]],
        [
            NodeType.CLASSIFICATION_TABLE,
            [promptRow('prompt_text'), promptRow('input_map'), inputMap],
            [promptRow('prompt_text'), promptRow('input_map'), inputMap],
        ],
        [NodeType.PYTHON, [nodeInstructions, inputMap], [nodeInstructions, inputMap]],
    ])('leaves out of the node-level list of a %s node only the field its panel shows', (type, errors, nodeLevel) => {
        const store = TestBed.inject(NodeSaveErrorsStore);
        store.setAll(new Map([['node-1', errors]]));

        expect(store.nodeLevelErrors({ id: 'node-1', type } as NodeModel)).toEqual(nodeLevel);
    });

    it("replaces one node's errors on a one-node save, keeping the other nodes'", () => {
        const store = TestBed.inject(NodeSaveErrorsStore);
        store.setAll(
            new Map([
                ['node-1', [inputMap]],
                ['node-2', [inputMap]],
            ])
        );

        store.setForNode('node-1', []);

        expect([...store.errors().keys()]).toEqual(['node-2']);
    });
});
