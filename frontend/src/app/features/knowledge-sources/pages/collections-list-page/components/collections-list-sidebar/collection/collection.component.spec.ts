import { signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';

import { PermissionsService } from '../../../../../../../services/auth/permissions.service';
import { StorageDragService } from '../../../../../../files/services/storage-drag.service';
import { RagStatus } from '../../../../../models/base-rag.model';
import { GetCollectionRequest } from '../../../../../models/collection.model';
import { DocumentsStorageService } from '../../../../../services/documents-storage.service';
import { CollectionComponent } from './collection.component';

describe('CollectionComponent', () => {
    // jsdom has no ResizeObserver; the name's overflow tooltip needs one.
    beforeEach(() => {
        vi.stubGlobal(
            'ResizeObserver',
            class {
                observe(): void {}
                unobserve(): void {}
                disconnect(): void {}
            }
        );
        TestBed.configureTestingModule({
            providers: [
                { provide: PermissionsService, useValue: { can: () => false, canAny: () => false } },
                { provide: StorageDragService, useValue: { isDragging: signal(false), draggedItems: signal([]) } },
                { provide: DocumentsStorageService, useValue: { isImporting: () => false } },
            ],
        });
    });
    afterEach(() => vi.unstubAllGlobals());

    it.each<[RagStatus, string]>([
        ['new', 'info'],
        ['processing', 'info'],
        ['completed', 'accent'],
        ['outdated', 'warning'],
        ['cancelled', 'warning'],
        ['partial', 'warning'],
        ['failed', 'error'],
    ])('shows a %s RAG in the %s tone', (status, tone) => {
        const fixture = TestBed.createComponent(CollectionComponent);
        fixture.componentRef.setInput('collection', {
            collection_id: 1,
            collection_name: 'Handbook',
            document_count: 2,
            rag_configurations: [{ rag_id: 5, rag_type: 'naive', status, indexing_usage: {} }],
        } as unknown as GetCollectionRequest);
        fixture.detectChanges();

        const badge = (fixture.nativeElement as HTMLElement).querySelector('.rag-configs .status-badge')!;
        expect(badge.querySelector('.status-badge__label')?.textContent?.trim()).toBe('Naive RAG');
        expect(badge.classList).toContain(`status-badge--${tone}`);
    });
});
