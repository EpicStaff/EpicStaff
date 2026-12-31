import { NO_ERRORS_SCHEMA } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { ConfirmationDialogService, ListComponent, ListRowComponent } from '@shared/components';

import { FileSizePipe } from '../../../../../../../shared/pipes/file-size.pipe';
import { DocumentsStorageService } from '../../../../../services/documents-storage.service';
import { CollectionFilesComponent } from './collection-files.component';

/** Permission and tooltip parts are not rendered; the rows and their error text are. */
function renderRows(documents: unknown[]): HTMLElement[] {
    TestBed.configureTestingModule({
        providers: [
            { provide: DocumentsStorageService, useValue: { isDeleting: () => false } },
            { provide: ConfirmationDialogService, useValue: {} },
        ],
    });
    TestBed.overrideComponent(CollectionFilesComponent, {
        set: { imports: [ListComponent, ListRowComponent, FileSizePipe], schemas: [NO_ERRORS_SCHEMA] },
    });
    const fixture = TestBed.createComponent(CollectionFilesComponent);
    fixture.componentRef.setInput('documents', documents);
    // A collection loaded without its own actions: the role decides.
    fixture.componentRef.setInput('collection', {});
    fixture.detectChanges();
    return Array.from(fixture.nativeElement.querySelectorAll('app-list-row'));
}

describe('CollectionFilesComponent empty file', () => {
    it('tells the user an empty file is empty and never shows it uploading, unlike a non-empty one', () => {
        const valid = { source_collection: 4, isValidType: true, isValidSize: true };
        const [emptyRow, notesRow] = renderRows([
            { ...valid, file_name: 'empty.txt', file_size: 0, file_type: 'txt', isNonEmpty: false },
            { ...valid, file_name: 'notes.txt', file_size: 8, file_type: 'txt', isNonEmpty: true },
        ]);

        expect(emptyRow.textContent).toContain('File is empty');
        expect(emptyRow.querySelector('.files__upload-spinner')).toBeNull();
        expect(notesRow.textContent).not.toContain('File is empty');
        expect(notesRow.querySelector('.files__upload-spinner')).not.toBeNull();
    });
});
