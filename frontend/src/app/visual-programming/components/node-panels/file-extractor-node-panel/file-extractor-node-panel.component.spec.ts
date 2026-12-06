import { provideHttpClient } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { Type } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { MachineFileAccessRow } from '@shared/components';
import { ActionCode, NodeType, ResourceCode } from '@shared/models';

import { AudioToTextNodeModel, FileExtractorNodeModel } from '../../../core/models/node.model';
import { BaseSidePanel } from '../../../core/models/node-panel.abstract';
import { READ_ONLY_FLOW_MESSAGE } from '../../../services/flow-readonly.service';
import { grantPermissions } from '../../../utils/testing/permissions.fixture';
import { AudioToTextNodePanelComponent } from '../audio-to-text-node-panel/audio-to-text-node-panel.component';
import { FileExtractorNodePanelComponent } from './file-extractor-node-panel.component';

const VIEW_ROW: MachineFileAccessRow = {
    storage_file: 12,
    can_list: 'unset',
    can_view: 'allow',
    can_edit: 'unset',
    can_delete: 'unset',
    reference_names: { storage_file: 'report.csv' },
};

const HIDDEN_ROW: MachineFileAccessRow = {
    storage_file: null,
    can_list: 'unset',
    can_view: 'allow',
    can_edit: 'unset',
    can_delete: 'unset',
    reference_names: { storage_file: 'payroll.xlsx' },
};

function fileNode<T extends NodeType.FILE_EXTRACTOR | NodeType.AUDIO_TO_TEXT>(type: T) {
    return {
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
        storageAccessList: [VIEW_ROW, HIDDEN_ROW],
    } as FileExtractorNodeModel | AudioToTextNodeModel;
}

type FilePanel = BaseSidePanel<FileExtractorNodeModel | AudioToTextNodeModel>;

describe.each([
    { name: 'File extractor', panel: FileExtractorNodePanelComponent, type: NodeType.FILE_EXTRACTOR },
    { name: 'Audio to text', panel: AudioToTextNodePanelComponent, type: NodeType.AUDIO_TO_TEXT },
] as const)('$name panel file access list', ({ panel, type }) => {
    function render(flowActions: ActionCode[] = [ActionCode.Read, ActionCode.Update]): ComponentFixture<FilePanel> {
        TestBed.configureTestingModule({ providers: [provideHttpClient(), provideHttpClientTesting()] });
        // No Files permission at all: the node stays editable, the backend judges its rows on save.
        grantPermissions({ [ResourceCode.Flows]: flowActions });
        const fixture = TestBed.createComponent(panel as Type<FilePanel>);
        fixture.componentRef.setInput('node', fileNode(type));
        fixture.detectChanges();
        return fixture;
    }

    const host = (fixture: ComponentFixture<FilePanel>): HTMLElement => fixture.nativeElement as HTMLElement;

    it('shows the node rows with the View column only, the hidden row by its name', () => {
        const fixture = render();

        const columns = Array.from(host(fixture).querySelectorAll('.file-table__col-perm')).map(
            (column) => column.getAttribute('aria-label')?.split(' ')[0]
        );
        expect(columns).toEqual(['View']);
        expect(host(fixture).textContent).toContain('payroll.xlsx');
        expect(fixture.componentInstance.isReadOnly()).toBe(false);
    });

    it('saves a toggled View on its row and keeps the hidden row', () => {
        const fixture = render();

        host(fixture).querySelector<HTMLButtonElement>('.perm-cell[aria-label^="report.csv, View:"]')!.click();

        expect(fixture.componentInstance.onSaveSilently()?.storageAccessList).toEqual([
            { ...VIEW_ROW, can_view: 'deny' },
            HIDDEN_ROW,
        ]);
    });

    it('locks the list in a flow the user may only view, saying why above it', () => {
        const fixture = render([ActionCode.Read]);

        expect(fixture.componentInstance.isReadOnly()).toBe(true);
        expect(host(fixture).querySelector('.perm-cell:not([disabled])')).toBeNull();
        expect(host(fixture).querySelector('.machine-files__locked')?.textContent).toContain(READ_ONLY_FLOW_MESSAGE);
    });

    it('shows no lock reason on an editable list', () => {
        expect(host(render()).querySelector('.machine-files__locked')).toBeNull();
    });
});
