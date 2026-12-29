import { HttpErrorResponse } from '@angular/common/http';
import { DebugElement, NO_ERRORS_SCHEMA } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { By } from '@angular/platform-browser';
import { ConfirmationDialogService, ConfirmationResultWithOptions } from '@shared/components';
import { firstValueFrom, Observable, of, Subject, throwError } from 'rxjs';

import { PermissionsService } from '../../../../services/auth/permissions.service';
import { ToastService } from '../../../../services/notifications';
import { StorageUploadLimits } from '../../../files/models/storage.models';
import { StorageApiService } from '../../../files/services/storage-api.service';
import { DisplayedListDocument, DocumentDetail, DocumentText } from '../../models/document.model';
import { DocumentsApiService } from '../../services/documents-api.service';
import { DocumentContentEditorComponent } from './document-content-editor.component';

const KNOWLEDGE_SIZE_LIMIT = 16;

const UPLOAD_LIMITS: StorageUploadLimits = {
    max_file_size: 1024,
    max_knowledge_file_size: KNOWLEDGE_SIZE_LIMIT,
    max_archive_size: 1024,
    free_bytes: 10 * 1024,
    archive_suffixes: ['.zip'],
    document_extensions: ['.docx'],
};

const TEXT_DOCUMENT: DisplayedListDocument = {
    document_id: 5,
    file_name: 'notes.txt',
    file_size: 8,
    file_type: 'txt',
    source_collection: 2,
    isValidType: true,
    isValidSize: true,
    isNonEmpty: true,
};

const OPENED: DocumentText = {
    document_id: 5,
    file_name: 'notes.txt',
    file_size: 8,
    file_type: 'txt',
    source_collection: 2,
    collection_name: 'Docs',
    content_hash: 'a'.repeat(64),
    shared_with_collections: [],
    text: 'old text',
};

interface Setup {
    canUpdate?: boolean;
    opened?: Partial<DocumentText>;
    getText?: () => Observable<DocumentText>;
    update?: () => Observable<DocumentDetail>;
    confirmResult?: boolean | 'close';
    scopeResult?: ConfirmationResultWithOptions | 'close';
    sharedWith?: string[];
    /** Limits not loaded yet: the server is authoritative, the client skips its size check. */
    uploadLimits?: StorageUploadLimits | null;
}

async function settle(fixture: ComponentFixture<DocumentContentEditorComponent>): Promise<void> {
    fixture.detectChanges();
    // The file is decoded asynchronously; let that finish before asserting.
    await new Promise((resolve) => setTimeout(resolve));
    fixture.detectChanges();
}

async function render(document: DisplayedListDocument, bytes: BlobPart, setup: Setup = {}) {
    const opened: DocumentText = {
        ...OPENED,
        shared_with_collections: (setup.sharedWith ?? []).map((name, index) => ({
            collection_id: 100 + index,
            collection_name: name,
        })),
        ...setup.opened,
    };
    const api = {
        getDocumentText: vi.fn<DocumentsApiService['getDocumentText']>(setup.getText ?? (() => of(opened))),
        updateDocumentContent: vi.fn<DocumentsApiService['updateDocumentContent']>(
            setup.update ?? (() => of<DocumentDetail>(opened))
        ),
    };
    const toast = { success: vi.fn(), error: vi.fn() };
    const confirm = vi.fn<ConfirmationDialogService['confirm']>(() => of(setup.confirmResult ?? true));
    const confirmWithOptions = vi.fn<ConfirmationDialogService['confirmWithOptions']>(() =>
        of(setup.scopeResult ?? { confirmed: true, checked: false })
    );
    const storageApi = {
        getUploadLimits: vi.fn<StorageApiService['getUploadLimits']>(() =>
            of(setup.uploadLimits === undefined ? UPLOAD_LIMITS : setup.uploadLimits)
        ),
    };
    TestBed.configureTestingModule({
        providers: [
            { provide: DocumentsApiService, useValue: api },
            { provide: ToastService, useValue: toast },
            { provide: ConfirmationDialogService, useValue: { confirm, confirmWithOptions } },
            { provide: PermissionsService, useValue: { can: () => setup.canUpdate ?? true } },
            { provide: StorageApiService, useValue: storageApi },
        ],
    });
    TestBed.overrideComponent(DocumentContentEditorComponent, { set: { imports: [], schemas: [NO_ERRORS_SCHEMA] } });
    const fixture = TestBed.createComponent(DocumentContentEditorComponent);
    fixture.componentRef.setInput('document', document);
    fixture.componentRef.setInput('blob', new Blob([bytes]));
    fixture.componentRef.setInput('fileName', document.file_name);
    await settle(fixture);

    const button = (label: string): DebugElement | undefined =>
        fixture.debugElement
            .queryAll(By.css('app-button'))
            .find((element) => element.nativeElement.textContent.trim() === label);
    const click = (label: string): void => {
        const target = button(label);
        if (!target) throw new Error(`No "${label}" button`);
        target.triggerEventHandler('click');
        fixture.detectChanges();
    };
    const monaco = (): DebugElement | null => fixture.debugElement.query(By.css('ngx-monaco-editor'));
    const type = (text: string): void => {
        monaco()!.triggerEventHandler('ngModelChange', text);
        fixture.detectChanges();
    };

    return { fixture, api, toast, confirm, confirmWithOptions, button, click, monaco, type };
}

/** A refused request's body: one error in the `{type, errors}` envelope. */
function refusal(code: string, detail: string): unknown {
    return { type: 'client_error', errors: [{ code, detail, attr: null, context: null }] };
}

describe('DocumentContentEditorComponent', () => {
    describe('offering the editor', () => {
        it.each<{
            case: string;
            document: DisplayedListDocument;
            bytes: BlobPart;
            canUpdate: boolean;
            offersEdit: boolean;
        }>([
            {
                case: 'a UTF-8 text document the user may update',
                document: TEXT_DOCUMENT,
                bytes: 'old text',
                canUpdate: true,
                offersEdit: true,
            },
            {
                case: 'a pdf',
                document: { ...TEXT_DOCUMENT, file_name: 'a.pdf', file_type: 'pdf' },
                bytes: 'x',
                canUpdate: true,
                offersEdit: false,
            },
            {
                // Saving a text the browser could not decode would write the replacement characters back.
                case: 'a text file that is not UTF-8',
                document: TEXT_DOCUMENT,
                bytes: new Uint8Array([0xc3, 0x28]),
                canUpdate: true,
                offersEdit: false,
            },
            {
                case: 'a user without update permission',
                document: TEXT_DOCUMENT,
                bytes: 'old text',
                canUpdate: false,
                offersEdit: false,
            },
        ])('offers Edit only for $case', async ({ document, bytes, canUpdate, offersEdit }) => {
            const { button } = await render(document, bytes, { canUpdate });

            expect(button('Edit') !== undefined).toBe(offersEdit);
        });
    });

    describe('opening the editor', () => {
        it('edits the text the server returned, not the previewed file', async () => {
            const { click, monaco, api } = await render(TEXT_DOCUMENT, 'old text', { opened: { text: 'server text' } });

            click('Edit');

            expect(api.getDocumentText).toHaveBeenCalledWith(5);
            expect(monaco()?.properties['ngModel']).toBe('server text');
        });

        it('stays in preview when the text arrives for a document no longer shown', async () => {
            const response = new Subject<DocumentText>();
            const { fixture, click, monaco } = await render(TEXT_DOCUMENT, 'old text', { getText: () => response });

            click('Edit');
            fixture.componentRef.setInput('document', { ...TEXT_DOCUMENT, document_id: 6 });
            fixture.detectChanges();
            response.next(OPENED);
            fixture.detectChanges();

            expect(monaco()).toBeNull();
        });
    });

    describe('saving', () => {
        it('saves the draft for this collection with the hash it opened, without asking, and asks the parent to reload', async () => {
            const { fixture, click, type, monaco, api, confirmWithOptions } = await render(TEXT_DOCUMENT, 'old text');
            const changed = vi.fn();
            fixture.componentInstance.contentChanged.subscribe(changed);

            click('Edit');
            type('new text');
            click('Save');

            expect(api.updateDocumentContent).toHaveBeenCalledWith(
                5,
                'notes.txt',
                'new text',
                'this_collection',
                OPENED.content_hash
            );
            // No other collection uses the file, so nothing is asked.
            expect(confirmWithOptions).not.toHaveBeenCalled();
            expect(changed).toHaveBeenCalled();
            expect(monaco()).toBeNull();
        });

        it('sends one request when Save is clicked twice', async () => {
            const pending = new Subject<DocumentDetail>();
            const { click, type, api } = await render(TEXT_DOCUMENT, 'old text', { update: () => pending });

            click('Edit');
            type('new text');
            click('Save');
            click('Save');

            expect(api.updateDocumentContent).toHaveBeenCalledTimes(1);
        });

        it('refuses a text larger than the upload limit', async () => {
            const { click, type, api, toast } = await render(TEXT_DOCUMENT, 'old text');

            click('Edit');
            type('a'.repeat(KNOWLEDGE_SIZE_LIMIT + 1));
            click('Save');

            expect(api.updateDocumentContent).not.toHaveBeenCalled();
            expect(toast.error).toHaveBeenCalled();
        });

        it('does not block the save on size when the upload limits have not loaded', async () => {
            const { click, type, api } = await render(TEXT_DOCUMENT, 'old text', { uploadLimits: null });

            click('Edit');
            type('a'.repeat(KNOWLEDGE_SIZE_LIMIT + 1));
            click('Save');

            // The client defers to the server; it does not reject on size here.
            expect(api.updateDocumentContent).toHaveBeenCalled();
        });

        it.each([
            [
                'someone else saved first',
                {
                    status: 409,
                    error: refusal('content_hash_conflict', 'Changed meanwhile.'),
                },
            ],
            [
                'the document is being indexed',
                {
                    status: 409,
                    error: refusal('document_indexing_in_progress', 'Being indexed in: Docs'),
                },
            ],
        ])('keeps the draft when %s', async (_, failure) => {
            const { click, type, monaco } = await render(TEXT_DOCUMENT, 'old text', {
                update: () => throwError(() => new HttpErrorResponse(failure)),
            });

            click('Edit');
            type('my edit');
            click('Save');

            expect(monaco()?.properties['ngModel']).toBe('my edit');
        });
    });

    describe('choosing where the change goes', () => {
        it.each<[ConfirmationResultWithOptions, string]>([
            [{ confirmed: true, checked: true }, 'all_collections'],
            [{ confirmed: true, checked: false }, 'this_collection'],
        ])('saves a file other collections use with the scope the user picked (%o)', async (scopeResult, scope) => {
            const { click, type, api } = await render(TEXT_DOCUMENT, 'old text', {
                sharedWith: ['Copies'],
                scopeResult,
            });

            click('Edit');
            type('new text');
            click('Save');

            expect(api.updateDocumentContent.mock.calls[0][3]).toBe(scope);
        });

        it.each<[string, ConfirmationResultWithOptions | 'close']>([
            ['cancelled', { confirmed: false, checked: true }],
            ['closed', 'close'],
        ])('saves nothing and keeps the draft when the dialog is %s', async (_, scopeResult) => {
            const { click, type, api, monaco } = await render(TEXT_DOCUMENT, 'old text', {
                sharedWith: ['Copies'],
                scopeResult,
            });

            click('Edit');
            type('new text');
            click('Save');

            expect(api.updateDocumentContent).not.toHaveBeenCalled();
            expect(monaco()?.properties['ngModel']).toBe('new text');
        });

        it('escapes collection names in the dialog', async () => {
            const { click, type, confirmWithOptions } = await render(TEXT_DOCUMENT, 'old text', {
                sharedWith: ['<b>Copies</b>'],
                scopeResult: 'close',
            });

            click('Edit');
            type('new text');
            click('Save');

            const message = confirmWithOptions.mock.calls[0]?.[0].message;
            expect(message).toContain('&lt;b&gt;Copies&lt;/b&gt;');
            expect(message).not.toContain('<b>Copies</b>');
        });
    });

    describe('unsaved changes', () => {
        it('asks before discarding an edit and keeps editing when declined', async () => {
            const { click, type, monaco, confirm } = await render(TEXT_DOCUMENT, 'old text', { confirmResult: false });

            click('Edit');
            type('my edit');
            click('Cancel');

            expect(confirm).toHaveBeenCalled();
            expect(monaco()).not.toBeNull();
        });

        it("asks before the parent drops an unsaved edit and returns the user's answer", async () => {
            const { fixture, click, type, confirm } = await render(TEXT_DOCUMENT, 'old text', {
                confirmResult: 'close',
            });
            click('Edit');
            type('my edit');

            const leave = await firstValueFrom(fixture.componentInstance.confirmDiscard());

            expect(fixture.componentInstance.hasUnsavedEdit()).toBe(true);
            expect(confirm).toHaveBeenCalled();
            expect(leave).toBe(false);
        });
    });
});
