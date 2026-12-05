import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { ActionCode, ResourceCode, UserSummary } from '@shared/models';
import { of } from 'rxjs';

import { PermissionsService } from '../../../../services/auth/permissions.service';
import { ConfigService } from '../../../../services/config';
import { StorageGraph, StorageItemInfo } from '../../models/storage.models';
import { StorageDetailsDialogComponent } from './storage-details-dialog.component';

const IVAN: UserSummary = { id: 1, display_name: 'Ivan Bohun', avatar_url: null };
const OLENA: UserSummary = { id: 2, display_name: 'Olena Pchilka', avatar_url: null };
const CREATED_AT = new Date(2026, 2, 12, 13, 28, 23).toISOString();
const EDITED_AT = new Date(2026, 2, 14, 9, 5, 0).toISOString();

const AUTHORED_FILE: StorageItemInfo = {
    id: 7,
    name: 'Copywriting.txt',
    path: 'Marketing/Copywriting.txt',
    type: 'file',
    size: 214_000,
    modified: EDITED_AT,
    created_by: IVAN,
    created_at: CREATED_AT,
    last_edited_by: OLENA,
    last_edited_at: EDITED_AT,
};

// A folder with no tracked authorship: the storage API sends nulls for every field.
const UNTRACKED_FOLDER: StorageItemInfo = {
    id: null,
    name: 'Marketing',
    path: 'Marketing/',
    type: 'folder',
    modified: EDITED_AT,
    created_by: null,
    created_at: null,
    last_edited_by: null,
    last_edited_at: null,
};

// A storage item built without the optional authorship keys at all.
const FILE_WITHOUT_AUTHORSHIP: StorageItemInfo = {
    name: 'Blog.pdf',
    path: 'Marketing/Blog.pdf',
    type: 'file',
};

interface RenderedDialog {
    title: string;
    /** Each body section in order: `authorship` for the authorship block, otherwise the section title. */
    sections: string[];
    names: string[];
}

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

function render(
    data: StorageItemInfo,
    can: (resource: ResourceCode, action: ActionCode) => boolean = ALL_PERMISSIONS
): RenderedDialog {
    const host = mount(data, can);
    const sections = Array.from(
        host.querySelectorAll<HTMLElement>('.storage-details-dialog__content > .storage-details-dialog__section')
    ).map((section) =>
        section.querySelector('app-authorship-details')
            ? 'authorship'
            : (section.querySelector('.storage-details-dialog__section-title')?.textContent?.trim() ?? '')
    );
    return {
        title: host.querySelector('.storage-details-dialog__title')?.textContent?.trim() ?? '',
        sections,
        names: Array.from(host.querySelectorAll<HTMLElement>('.authorship-details__name')).map(
            (name) => name.textContent?.trim() ?? ''
        ),
    };
}

describe('StorageDetailsDialogComponent authorship', () => {
    it('shows the owner and last editor of a file above the existing sections', () => {
        expect(render(AUTHORED_FILE)).toEqual({
            title: 'File Details',
            sections: ['authorship', 'DATA', 'STORAGE PATH', 'USED IN FLOWS', 'WHO HAS ACCESS'],
            names: ['Ivan Bohun', 'Olena Pchilka'],
        });
    });

    it('shows the authorship block of a folder with untracked authorship as dashes', () => {
        expect(render(UNTRACKED_FOLDER)).toEqual({
            title: 'Folder Details',
            sections: ['authorship', 'DATA', 'STORAGE PATH', 'USED IN FLOWS', 'WHO HAS ACCESS'],
            names: ['—', '—'],
        });
    });

    it('treats authorship fields missing from the item like null ones', () => {
        expect(render(FILE_WITHOUT_AUTHORSHIP).names).toEqual(['—', '—']);
    });
});

describe('StorageDetailsDialogComponent used in flows', () => {
    it('hides the flows the item is used in from a user who cannot read flows', () => {
        const canAllButReadFlows = (resource: ResourceCode, action: ActionCode): boolean =>
            !(resource === ResourceCode.Flows && action === ActionCode.Read);

        expect(render(AUTHORED_FILE, canAllButReadFlows).sections).toEqual([
            'authorship',
            'DATA',
            'STORAGE PATH',
            'WHO HAS ACCESS',
        ]);
    });

    it('names a flow the user cannot view, with a lock, next to the ones they can', () => {
        const host = mount(AUTHORED_FILE, ALL_PERMISSIONS, [
            { id: 4, name: 'Billing' },
            { id: null, name: 'Payroll' },
            { id: null, name: 'Bonuses' },
        ]);

        const chips = Array.from(host.querySelectorAll<HTMLElement>('.storage-details-dialog__chip'));
        expect(chips.map((chip) => chip.textContent?.trim())).toEqual(['Billing', 'Payroll', 'Bonuses']);
        const locked = chips.map(
            (chip) => chip.querySelector(`[aria-label="You don't have access to this flow"]`) !== null
        );
        expect(locked).toEqual([false, true, true]);
    });
});

describe('StorageDetailsDialogComponent who has access', () => {
    it('asks who has access to the item by its path', () => {
        mount(AUTHORED_FILE);

        TestBed.tick();
        TestBed.inject(HttpTestingController).expectOne('/api/storage/role-access/?path=Marketing/Copywriting.txt');
    });

    it.each([
        {
            case: 'a user who cannot read roles',
            item: AUTHORED_FILE,
            can: (resource: ResourceCode): boolean => resource !== ResourceCode.Roles,
        },
        {
            case: 'an item the user cannot view',
            item: { ...AUTHORED_FILE, entity_actions_allowed: [ActionCode.Update] },
            can: ALL_PERMISSIONS,
        },
    ])('is not shown to $case, and nothing is asked', ({ item, can }) => {
        expect(render(item, can).sections).not.toContain('WHO HAS ACCESS');

        TestBed.tick();
        TestBed.inject(HttpTestingController).verify();
    });
});
