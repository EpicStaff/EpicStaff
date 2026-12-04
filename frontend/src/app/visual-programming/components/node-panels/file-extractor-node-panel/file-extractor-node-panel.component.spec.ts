import { provideHttpClient } from '@angular/common/http';
import { TestBed } from '@angular/core/testing';
import { ActionCode, ActivePermissions, NodeType, ResourceCode } from '@shared/models';

import { PermissionsService } from '../../../../services/auth/permissions.service';
import { FileExtractorNodeModel } from '../../../core/models/node.model';
import { FileExtractorNodePanelComponent } from './file-extractor-node-panel.component';

const NODE: FileExtractorNodeModel = {
    id: 'extractor-1',
    backendId: 4,
    nodeUuid: null,
    type: NodeType.FILE_EXTRACTOR,
    node_name: 'Extract',
    data: undefined,
    position: { x: 0, y: 0 },
    ports: null,
    size: { width: 200, height: 100 },
    input_map: {},
    output_variable_path: null,
};

function grantFilesPermissions(files: ActionCode[]): void {
    TestBed.inject(PermissionsService).setActivePermissions({
        org_id: 1,
        is_superadmin: false,
        role: { id: 1, name: 'Custom' },
        permissions: {
            [ResourceCode.Files]: files,
            [ResourceCode.Flows]: [ActionCode.Update],
        } as unknown as ActivePermissions['permissions'],
    });
}

describe('FileExtractorNodePanelComponent', () => {
    beforeEach(() => TestBed.configureTestingModule({ providers: [provideHttpClient()] }));

    it('locks the panel and saves nothing without Files:Read, once the permissions are loaded', () => {
        // Until the permissions load the whole editor is read-only (no Flows:Update yet), so start from a loaded role.
        grantFilesPermissions([ActionCode.Read]);
        const fixture = TestBed.createComponent(FileExtractorNodePanelComponent);
        fixture.componentRef.setInput('node', NODE);
        fixture.detectChanges();
        const panel = fixture.componentInstance;
        expect(panel.form.enabled).toBe(true);

        grantFilesPermissions([ActionCode.Create, ActionCode.Update]);
        fixture.detectChanges();

        expect(panel.form.disabled).toBe(true);
        expect(panel.onSave()).toBeNull();
        expect(panel.onSaveSilently()).toBeNull();

        grantFilesPermissions([ActionCode.Read]);
        fixture.detectChanges();

        expect(panel.form.enabled).toBe(true);
    });
});
