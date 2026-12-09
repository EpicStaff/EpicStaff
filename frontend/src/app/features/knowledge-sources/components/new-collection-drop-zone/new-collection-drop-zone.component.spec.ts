// Pins what a drop on the blank space creates, and which permissions or an in-flight creation refuse it. Component layer, in a host.
import { Component, signal, WritableSignal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { ActionCode, ResourceCode } from '@shared/models';

import { PermissionsService } from '../../../../services/auth/permissions.service';
import { StorageItem } from '../../../files/models/storage.models';
import { StorageDragService } from '../../../files/services/storage-drag.service';
import { CollectionDropTargetDirective } from '../../directives/collection-drop-target.directive';
import { CollectionCreationService } from '../../services/collection-creation.service';
import { DocumentsStorageService } from '../../services/documents-storage.service';
import { NewCollectionDropZoneComponent } from './new-collection-drop-zone.component';

@Component({
    imports: [NewCollectionDropZoneComponent, CollectionDropTargetDirective],
    template: `
        <app-new-collection-drop-zone>
            <div class="blank">
                <span class="blank-text">blank</span>
                <div
                    class="card"
                    [appCollectionDropTarget]="3"
                >
                    <span class="card-text">card</span>
                </div>
            </div>
        </app-new-collection-drop-zone>
    `,
})
class HostComponent {}

const report: StorageItem = { id: 5, name: 'report.pdf', path: 'report.pdf', type: 'file', size: 10 };
const folder: StorageItem = { id: 6, name: 'raw', path: 'raw/', type: 'folder' };
const computerFiles = [new File(['a'], 'notes.md')] as unknown as FileList;

describe('NewCollectionDropZoneComponent', () => {
    let fixture: ComponentFixture<HostComponent>;
    let storageDrag: StorageDragService;
    let granted: Set<string>;
    let isCreating: WritableSignal<boolean>;
    let creation: {
        isCreating: typeof isCreating;
        createCollectionFromStorage: ReturnType<typeof vi.fn>;
        createCollectionFromFiles: ReturnType<typeof vi.fn>;
    };
    let documentsStorage: { isImporting: () => boolean; importFromStorage: ReturnType<typeof vi.fn> };

    function query(selector: string): HTMLElement {
        return (fixture.nativeElement as HTMLElement).querySelector(selector) as HTMLElement;
    }

    /** A drag event; without a live storage drag it carries files from the computer (`['Files']`). */
    function dispatch(type: string, element: HTMLElement): void {
        const types = storageDrag.isDragging() ? ['text/plain'] : ['Files'];
        const event = Object.assign(new Event(type, { bubbles: true, cancelable: true }), {
            relatedTarget: null,
            dataTransfer: { types, files: computerFiles, dropEffect: 'none' },
        });
        element.dispatchEvent(event);
        fixture.detectChanges();
    }

    function startStorageDrag(): void {
        storageDrag.start(report, [report, folder]);
        fixture.detectChanges();
    }

    beforeEach(() => {
        granted = new Set([
            `${ResourceCode.KnowledgeSources}:${ActionCode.Create}`,
            `${ResourceCode.KnowledgeSources}:${ActionCode.Update}`,
            `${ResourceCode.KnowledgeSources}:${ActionCode.Read}`,
            `${ResourceCode.Files}:${ActionCode.Read}`,
        ]);
        isCreating = signal(false);
        creation = {
            isCreating,
            createCollectionFromStorage: vi.fn(),
            createCollectionFromFiles: vi.fn(),
        };
        documentsStorage = { isImporting: () => false, importFromStorage: vi.fn() };

        TestBed.configureTestingModule({
            imports: [HostComponent],
            providers: [
                {
                    provide: PermissionsService,
                    useValue: {
                        can: (resource: ResourceCode, action: ActionCode) => granted.has(`${resource}:${action}`),
                    },
                },
                { provide: CollectionCreationService, useValue: creation },
                { provide: DocumentsStorageService, useValue: documentsStorage },
            ],
        });
        storageDrag = TestBed.inject(StorageDragService);
        fixture = TestBed.createComponent(HostComponent);
        fixture.detectChanges();
    });

    afterEach(() => storageDrag.end());

    it('creates a collection from the whole storage drag set, or from dropped computer files', () => {
        startStorageDrag();
        dispatch('drop', query('.blank'));
        storageDrag.end();
        fixture.detectChanges();
        dispatch('drop', query('.blank'));

        expect(creation.createCollectionFromStorage.mock.calls).toEqual([[[report, folder]]]);
        expect(creation.createCollectionFromFiles.mock.calls).toEqual([[computerFiles]]);
    });

    it('leaves a storage drop on a collection card to that collection', () => {
        startStorageDrag();

        dispatch('drop', query('.card-text'));

        expect(documentsStorage.importFromStorage).toHaveBeenCalledWith(3, [report, folder]);
        expect(creation.createCollectionFromStorage).not.toHaveBeenCalled();
    });

    it('refuses drops while a collection is being created', () => {
        isCreating.set(true);
        fixture.detectChanges();

        dispatch('drop', query('.blank'));
        startStorageDrag();
        dispatch('drop', query('.blank'));

        expect(creation.createCollectionFromFiles).not.toHaveBeenCalled();
        expect(creation.createCollectionFromStorage).not.toHaveBeenCalled();
    });

    it.each<[string, string, number]>([
        [
            'refuses every drop without knowledge-source create',
            `${ResourceCode.KnowledgeSources}:${ActionCode.Create}`,
            0,
        ],
        [
            'refuses every drop without knowledge-source update',
            `${ResourceCode.KnowledgeSources}:${ActionCode.Update}`,
            0,
        ],
        [
            'refuses storage items, not computer files, without knowledge-source read',
            `${ResourceCode.KnowledgeSources}:${ActionCode.Read}`,
            1,
        ],
        [
            'refuses storage items, not computer files, without files read',
            `${ResourceCode.Files}:${ActionCode.Read}`,
            1,
        ],
    ])('%s', (_case, permission, expectedFileDrops) => {
        granted.delete(permission);

        dispatch('drop', query('.blank'));
        startStorageDrag();
        dispatch('drop', query('.blank'));

        expect(creation.createCollectionFromFiles).toHaveBeenCalledTimes(expectedFileDrops);
        expect(creation.createCollectionFromStorage).not.toHaveBeenCalled();
    });
});
