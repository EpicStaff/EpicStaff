import { DIALOG_DATA } from '@angular/cdk/dialog';
import { TestBed } from '@angular/core/testing';
import { ConfirmationDialogService } from '@shared/components';
import { ActionCode, ResourceCode } from '@shared/models';

import { PermissionsService } from '../../../../services/auth/permissions.service';
import { provideFakeDialogRef } from '../../../../shared/components/dialog-shell/testing/fake-dialog-ref';
import { StorageGraph, StorageItemInfo } from '../../models/storage.models';
import { StorageApiService } from '../../services/storage-api.service';
import { StorageDetailsDialogComponent } from './storage-details-dialog.component';

const FILE: StorageItemInfo = {
    id: 7,
    name: 'Copywriting.txt',
    path: 'Marketing/Copywriting.txt',
    type: 'file',
};

const USED_IN: StorageGraph[] = [
    { id: 1, name: 'Sales' },
    { id: 2, name: 'Support' },
];

// jsdom has no ResizeObserver; the overflow tooltip on the dialog title only needs it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

describe('StorageDetailsDialogComponent used in flows', () => {
    beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
    afterEach(() => vi.unstubAllGlobals());

    it('hides the flows the item is used in from a user who cannot read flows', () => {
        const canAllButReadFlows = (resource: ResourceCode, action: ActionCode): boolean =>
            !(resource === ResourceCode.Flows && action === ActionCode.Read);
        TestBed.configureTestingModule({
            providers: [
                { provide: PermissionsService, useValue: { can: canAllButReadFlows } },
                { provide: DIALOG_DATA, useValue: { ...FILE, usedIn: [{ id: 1, name: 'Sales' }] } },
                provideFakeDialogRef(),
                { provide: StorageApiService, useValue: {} },
                { provide: ConfirmationDialogService, useValue: {} },
            ],
        });
        const fixture = TestBed.createComponent(StorageDetailsDialogComponent);
        fixture.detectChanges();

        const host = fixture.nativeElement as HTMLElement;
        expect(host.textContent).not.toContain('USED IN FLOWS');
        expect(host.textContent).not.toContain('Sales');
    });

    // Removing a file from a flow edits the flow, so the server asks for UPDATE on flows, not DELETE on files.
    it.each([
        {
            granted: 'read and update flows',
            grants: [`${ResourceCode.Flows}:${ActionCode.Read}`, `${ResourceCode.Flows}:${ActionCode.Update}`],
            expectedButtons: 2,
        },
        {
            granted: 'read flows and delete files',
            grants: [`${ResourceCode.Flows}:${ActionCode.Read}`, `${ResourceCode.Files}:${ActionCode.Delete}`],
            expectedButtons: 0,
        },
    ])(
        'offers to remove the item from each flow only to a user who can update flows ($granted)',
        ({ grants, expectedButtons }) => {
            const can = (resource: ResourceCode, action: ActionCode): boolean =>
                grants.includes(`${resource}:${action}`);
            TestBed.configureTestingModule({
                providers: [
                    { provide: PermissionsService, useValue: { can } },
                    { provide: DIALOG_DATA, useValue: { ...FILE, usedIn: USED_IN } },
                    provideFakeDialogRef(),
                    { provide: StorageApiService, useValue: {} },
                    { provide: ConfirmationDialogService, useValue: {} },
                ],
            });
            const fixture = TestBed.createComponent(StorageDetailsDialogComponent);
            fixture.detectChanges();

            const host = fixture.nativeElement as HTMLElement;
            expect(host.querySelectorAll('.storage-details-dialog__chip-remove').length).toBe(expectedButtons);
        }
    );
});
