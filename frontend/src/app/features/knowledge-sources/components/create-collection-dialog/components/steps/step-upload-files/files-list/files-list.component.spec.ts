import { NO_ERRORS_SCHEMA } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { ConfirmationDialogService, ListComponent, ListRowComponent } from '@shared/components';

import { FileSizePipe } from '../../../../../../../../shared/pipes/file-size.pipe';
import { DocumentsStorageService } from '../../../../../../services/documents-storage.service';
import { FilesListComponent } from './files-list.component';

/** Permission, tooltip and drag-drop parts are not rendered; the rows and their error text are. */
function renderList(documents: unknown[]): HTMLElement {
    TestBed.configureTestingModule({
        providers: [
            { provide: DocumentsStorageService, useValue: { isDeleting: () => false } },
            { provide: ConfirmationDialogService, useValue: {} },
        ],
    });
    TestBed.overrideComponent(FilesListComponent, {
        set: { imports: [ListComponent, ListRowComponent, FileSizePipe], schemas: [NO_ERRORS_SCHEMA] },
    });
    const fixture = TestBed.createComponent(FilesListComponent);
    fixture.componentRef.setInput('documents', documents);
    fixture.componentRef.setInput('canEdit', true);
    fixture.detectChanges();
    return fixture.nativeElement;
}

describe('FilesListComponent empty file', () => {
    it('marks an empty file as a validation error that is never uploaded, and leaves a non-empty one uploading', () => {
        const valid = { source_collection: 4, isValidType: true, isValidSize: true };
        const list = renderList([
            { ...valid, file_name: 'empty.txt', file_size: 0, isNonEmpty: false },
            { ...valid, file_name: 'notes.txt', file_size: 8, isNonEmpty: true },
        ]);
        const [emptyRow, notesRow] = Array.from(list.querySelectorAll<HTMLElement>('app-list-row'));

        expect(list.querySelector('.list__title')?.textContent).toContain('File validation errors');
        expect(emptyRow.textContent).toContain('File is empty');
        expect(emptyRow.querySelector('.list__upload-spinner')).toBeNull();
        expect(notesRow.textContent).not.toContain('File is empty');
        expect(notesRow.querySelector('.list__upload-spinner')).not.toBeNull();
    });
});
