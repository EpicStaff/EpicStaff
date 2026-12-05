// Pins what a storage drop on a collection imports, when a running import or a missing collection refuses it, and
// which permissions refuse it. Directive layer, in a host.
// Side-effect import: DocumentsStorageService's dependency graph reaches shared/utils/http-error.util.ts,
// which reads the `validationErrors` augmentation declared by this interceptor module.
import '../../../core/interceptors/validation-errors.interceptor';

import { Component, signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { ActionCode, ResourceCode } from '@shared/models';
import { Subject } from 'rxjs';

import { PermissionsService } from '../../../services/auth/permissions.service';
import { ToastService } from '../../../services/notifications';
import { StorageItem } from '../../files/models/storage.models';
import { StorageDragService } from '../../files/services/storage-drag.service';
import { ImportFromStorageResponse } from '../models/document.model';
import { CollectionsApiService } from '../services/collections-api.service';
import { CollectionsStorageService } from '../services/collections-storage.service';
import { DocumentsApiService } from '../services/documents-api.service';
import { CollectionDropTargetDirective } from './collection-drop-target.directive';

@Component({
    imports: [CollectionDropTargetDirective],
    template: `
        <div
            class="outer"
            (drop)="outerDrops = outerDrops + 1"
        >
            <div
                class="target"
                [appCollectionDropTarget]="collectionId()"
            >
                <span class="child">child</span>
            </div>
        </div>
    `,
})
class HostComponent {
    readonly collectionId = signal<number | null | undefined>(3);
    outerDrops = 0;
}

const report: StorageItem = { id: 5, name: 'report.pdf', path: 'report.pdf', type: 'file', size: 10 };
const folder: StorageItem = { id: 6, name: 'raw', path: 'raw/', type: 'folder' };

describe('CollectionDropTargetDirective', () => {
    let fixture: ComponentFixture<HostComponent>;
    let storageDrag: StorageDragService;
    let granted: Set<string>;
    /** The loaded collections by id: `entity_actions_allowed` is the user's actions on each. */
    let loadedCollections: Map<number, { entity_actions_allowed?: ActionCode[] }>;
    let pendingImport: Subject<ImportFromStorageResponse>;
    let documentsApi: { importFromStorage: ReturnType<typeof vi.fn> };

    function target(): HTMLElement {
        return (fixture.nativeElement as HTMLElement).querySelector('.target') as HTMLElement;
    }

    function dispatch(type: string): void {
        target().dispatchEvent(
            Object.assign(new Event(type, { bubbles: true, cancelable: true }), { relatedTarget: null })
        );
        fixture.detectChanges();
    }

    function startDrag(): void {
        storageDrag.start(report, [report, folder]);
        fixture.detectChanges();
    }

    beforeEach(() => {
        granted = new Set([
            `${ResourceCode.KnowledgeSources}:${ActionCode.Update}`,
            `${ResourceCode.Files}:${ActionCode.Read}`,
        ]);
        loadedCollections = new Map();
        pendingImport = new Subject();
        documentsApi = { importFromStorage: vi.fn(() => pendingImport) };

        TestBed.configureTestingModule({
            imports: [HostComponent],
            providers: [
                {
                    provide: PermissionsService,
                    useValue: {
                        can: (resource: ResourceCode, action: ActionCode) => granted.has(`${resource}:${action}`),
                    },
                },
                {
                    provide: CollectionsStorageService,
                    useValue: { findCollection: (id: number) => loadedCollections.get(id) },
                },
                { provide: CollectionsApiService, useValue: {} },
                { provide: DocumentsApiService, useValue: documentsApi },
                { provide: ToastService, useValue: { success: vi.fn(), warning: vi.fn(), error: vi.fn() } },
            ],
        });
        storageDrag = TestBed.inject(StorageDragService);
        fixture = TestBed.createComponent(HostComponent);
        fixture.detectChanges();
    });

    afterEach(() => storageDrag.end());

    it('imports the whole drag set into the bound collection once, refusing drops while that import runs', () => {
        startDrag();

        dispatch('drop');
        dispatch('drop');

        expect(documentsApi.importFromStorage.mock.calls).toEqual([[3, [5, 6]]]);
        expect(fixture.componentInstance.outerDrops).toBe(0);
    });

    it('accepts a drop again once the running import has failed', () => {
        startDrag();
        dispatch('drop');

        pendingImport.error(new Error('boom'));
        fixture.detectChanges();
        dispatch('drop');

        expect(documentsApi.importFromStorage).toHaveBeenCalledTimes(2);
    });

    it.each([null, undefined])('imports nothing without a collection (%s)', (collectionId) => {
        fixture.componentInstance.collectionId.set(collectionId);
        startDrag();

        dispatch('drop');

        expect(documentsApi.importFromStorage).not.toHaveBeenCalled();
    });

    it('imports nothing without Files:Read', () => {
        granted.delete(`${ResourceCode.Files}:${ActionCode.Read}`);
        startDrag();

        dispatch('drop');

        expect(documentsApi.importFromStorage).not.toHaveBeenCalled();
    });

    // Importing into a collection edits it: the collection's own actions decide, the role only for one not loaded.
    it.each<[string, ActionCode[] | undefined, boolean, boolean]>([
        [
            'imports into a collection that allows Edit, whatever the role says',
            [ActionCode.Read, ActionCode.Update],
            false,
            true,
        ],
        ['imports nothing into a collection that allows only View', [ActionCode.Read], true, false],
        ['follows the role for a collection not loaded', undefined, false, false],
    ])('%s', (_case, collectionActions, roleCanEdit, imported) => {
        if (collectionActions) loadedCollections.set(3, { entity_actions_allowed: collectionActions });
        if (!roleCanEdit) granted.delete(`${ResourceCode.KnowledgeSources}:${ActionCode.Update}`);
        startDrag();

        dispatch('drop');

        expect(documentsApi.importFromStorage.mock.calls.length > 0).toBe(imported);
    });
});
