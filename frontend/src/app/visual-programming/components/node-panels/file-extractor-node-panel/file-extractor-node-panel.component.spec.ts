import { provideHttpClient } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { Type } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { ActionCode, NodeType, ResourceCode } from '@shared/models';

import { AudioToTextNodeModel, FileExtractorNodeModel } from '../../../core/models/node.model';
import { BaseSidePanel } from '../../../core/models/node-panel.abstract';
import { grantPermissions } from '../../../utils/testing/permissions.fixture';
import { AudioToTextNodePanelComponent } from '../audio-to-text-node-panel/audio-to-text-node-panel.component';
import { provideFlowFiles, toggleFlowFile } from '../shared/node-flow-files-field/node-flow-files-field.testing';
import { FileExtractorNodePanelComponent } from './file-extractor-node-panel.component';

type FilePanel = BaseSidePanel<FileExtractorNodeModel | AudioToTextNodeModel>;

/** The picker's list may observe its size; jsdom has no ResizeObserver. */
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

describe.each([
    { name: 'File extractor', panel: FileExtractorNodePanelComponent, type: NodeType.FILE_EXTRACTOR },
    { name: 'Audio to text', panel: AudioToTextNodePanelComponent, type: NodeType.AUDIO_TO_TEXT },
] as const)('$name panel files', ({ panel, type }) => {
    beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
    afterEach(() => vi.unstubAllGlobals());

    it('saves the node with the picks of its Files field, where a row needs View only', () => {
        TestBed.configureTestingModule({ providers: [provideHttpClient(), provideHttpClientTesting()] });
        grantPermissions({ [ResourceCode.Flows]: [ActionCode.Read, ActionCode.Update] });
        provideFlowFiles();
        const fixture = TestBed.createComponent(panel as Type<FilePanel>);
        fixture.componentRef.setInput('node', {
            id: `${type}-1`,
            backendId: 4,
            nodeUuid: null,
            type,
            node_name: 'Read files',
            data: undefined,
            position: { x: 0, y: 0 },
            ports: null,
            size: { width: 200, height: 100 },
            input_map: {},
            output_variable_path: null,
            graphStorageFilePermissions: [null],
        } as FileExtractorNodeModel | AudioToTextNodeModel);
        fixture.detectChanges();

        // `finance/` gives Edit too, which the reader lacks: only a View-only field lets them choose it.
        toggleFlowFile(fixture, 'finance/');
        const picks = fixture.componentInstance.onSaveSilently()?.graphStorageFilePermissions;

        expect(picks).toHaveLength(2);
        expect(picks).toEqual(expect.arrayContaining([null, 14]));
    });
});
