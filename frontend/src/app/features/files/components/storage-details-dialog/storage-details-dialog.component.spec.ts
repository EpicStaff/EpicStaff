import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { ActionCode, ResourceCode } from '@shared/models';
import { of } from 'rxjs';

import { PermissionsService } from '../../../../services/auth/permissions.service';
import { ConfigService } from '../../../../services/config';
import { StorageGraph, StorageItemInfo } from '../../models/storage.models';
import { StorageDetailsDialogComponent } from './storage-details-dialog.component';

const FILE: StorageItemInfo = {
    id: 7,
    name: 'Copywriting.txt',
    path: 'Marketing/Copywriting.txt',
    type: 'file',
};

const ALL_PERMISSIONS = (): boolean => true;

function mount(
    data: StorageItemInfo,
    can: (resource: ResourceCode, action: ActionCode) => boolean = ALL_PERMISSIONS,
    usedIn: StorageGraph[] = []
): HTMLElement {
    TestBed.configureTestingModule({
        providers: [
            provideHttpClient(),
            provideHttpClientTesting(),
            provideRouter([]),
            { provide: ConfigService, useValue: { apiUrl: '/api/' } },
            {
                provide: PermissionsService,
                useValue: { can, loadCatalog: () => of({ actions: [], resource_types: [] }) },
            },
            { provide: DIALOG_DATA, useValue: { ...data, usedIn } },
            { provide: DialogRef, useValue: { close: vi.fn() } },
        ],
    });
    const fixture = TestBed.createComponent(StorageDetailsDialogComponent);
    fixture.detectChanges();
    return fixture.nativeElement as HTMLElement;
}

describe('StorageDetailsDialogComponent used in flows', () => {
    it('hides the flows the item is used in from a user who cannot read flows', () => {
        const canAllButReadFlows = (resource: ResourceCode, action: ActionCode): boolean =>
            !(resource === ResourceCode.Flows && action === ActionCode.Read);

        const host = mount(FILE, canAllButReadFlows, [{ id: 1, name: 'Sales' }]);

        expect(host.textContent).not.toContain('USED IN FLOWS');
        expect(host.textContent).not.toContain('Sales');
    });

    it('names a flow the user cannot view, with a lock, next to the ones they can', () => {
        const host = mount(FILE, ALL_PERMISSIONS, [
            { id: 4, name: 'Billing' },
            { id: null, name: 'Payroll' },
        ]);

        const chips = Array.from(host.querySelectorAll<HTMLElement>('.storage-details-dialog__chip'));
        expect(chips.map((chip) => chip.textContent?.trim())).toEqual(['Billing', 'Payroll']);
        const locked = chips.map(
            (chip) => chip.querySelector(`[aria-label="You don't have access to this flow"]`) !== null
        );
        expect(locked).toEqual([false, true]);
    });
});

describe('StorageDetailsDialogComponent who has access', () => {
    it.each([
        {
            case: 'a user who cannot read roles',
            item: FILE,
            can: (resource: ResourceCode): boolean => resource !== ResourceCode.Roles,
        },
        {
            case: 'an item the user cannot view',
            item: { ...FILE, entity_actions_allowed: [ActionCode.Update] },
            can: ALL_PERMISSIONS,
        },
    ])('is not shown to $case, and nothing is asked', ({ item, can }) => {
        const host = mount(item, can);

        expect(host.textContent).not.toContain('WHO HAS ACCESS');
        TestBed.tick();
        TestBed.inject(HttpTestingController).verify();
    });
});
