import { HttpTestingController } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';

import {
    PYTHON_TOOLS,
    pythonTool,
    STORAGE,
    STORAGE_READ,
    TOOL_LABELS,
    ZETA,
} from '../../tools/utils/builtin-tool-labels.testing';
import { loadedToolsStore } from './explorer-tools-store.testing';
import { UNLABELED_FILTER_VALUE } from './label-scope';

describe('ExplorerToolsStore label filter with built-in labels', () => {
    it.each<[string, string[], string[]]>([
        [
            'a parent built-in label lists the tools carrying its child labels',
            [String(STORAGE)],
            ['File Create Tool', 'File Info Tool'],
        ],
        ['a child built-in label lists only its tools', [String(STORAGE_READ)], ['File Info Tool']],
        [
            'Unlabeled leaves out built-in tools, which always carry a built-in label',
            [UNLABELED_FILTER_VALUE],
            ['Bare Tool'],
        ],
    ])('%s', async (_case, ticked, expected) => {
        const store = await loadedToolsStore(PYTHON_TOOLS, TOOL_LABELS);

        store.labels.filter.set(ticked);
        TestBed.tick();

        expect(store.tree().map((node) => (node.kind === 'tool' ? node.label : node.kind))).toEqual(expected);
    });
});

describe('ExplorerToolsStore new tool while the label filter is on', () => {
    it('gives the new tool only the ticked organization labels, never a built-in one', async () => {
        const store = await loadedToolsStore(PYTHON_TOOLS, TOOL_LABELS);
        const backend = TestBed.inject(HttpTestingController);
        store.labels.filter.set([String(STORAGE_READ), String(ZETA)]);
        TestBed.tick();

        store.beginCreateTool('custom');
        store.draftCreated('custom', pythonTool(9, 'New Tool'), store.draftTool()?.labelIds ?? []);

        const patch = backend.expectOne(
            (request) => request.method === 'PATCH' && request.url === '/api/python-code-tool/9/'
        );
        expect(patch.request.body.labels).toEqual([ZETA]);
    });
});
