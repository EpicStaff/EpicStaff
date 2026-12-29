import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { provideHttpClient } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { Component, input, signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { FormControl, FormGroup } from '@angular/forms';

import { PermissionsService } from '../../../../services/auth/permissions.service';
import { ToastService } from '../../../../services/notifications';
import {
    closeResults,
    createFakeDialogRef,
    FakeDialogRef,
} from '../../../../shared/components/dialog-shell/testing/fake-dialog-ref';
import { NaiveRagChunkStrategy } from '../../enums/naive-rag-chunk-strategy';
import { NaiveRagDocumentsStorageService } from '../../services/naive-rag-documents-storage.service';
import { DocumentChunksSectionComponent } from '../document-chunks-section/document-chunks-section.component';
import { TableDocument } from '../naive-rag-configuration/configuration-table/configuration-table.interface';
import { DocumentConfigComponent } from './document-config/document-config.component';
import { EditFileParametersDialogComponent } from './edit-file-parameters-dialog.component';

// jsdom has no ResizeObserver; the overflow tooltip on the dialog title only needs it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

/** The parameter form: a strategy and its parameters, as the real one builds them. */
@Component({ selector: 'app-document-config', template: '' })
class DocumentConfigStubComponent {
    readonly document = input.required<TableDocument>();
    readonly ragId = input.required<number>();
    readonly collection = input.required<object>();
    readonly selectedStrategy = signal<NaiveRagChunkStrategy | null>(NaiveRagChunkStrategy.TOKEN);
    readonly form = new FormGroup({
        strategyParams: new FormGroup({
            mainParams: new FormGroup({ chunk_size: new FormControl(200) }),
            additionalParams: new FormGroup({}),
        }),
    });
}

@Component({ selector: 'app-document-chunks-section', template: '<ng-content />' })
class DocumentChunksSectionStubComponent {
    readonly naiveRagId = input.required<number>();
    readonly collectionId = input.required<number>();
    readonly selectedDocumentId = input<number | null>(null);
    runChunking(): void {}
}

const OPEN_DOCUMENT_ID = 11;

const DOCUMENT = {
    naive_rag_document_id: OPEN_DOCUMENT_ID,
    file_name: 'orders.md',
    chunk_strategy: NaiveRagChunkStrategy.TOKEN,
    chunk_size: 200,
    additional_params: {},
} as unknown as TableDocument;

describe('EditFileParametersDialogComponent closing', () => {
    let fixture: ComponentFixture<EditFileParametersDialogComponent>;
    let dialogRef: FakeDialogRef;
    let pending: Map<number, unknown>;

    beforeEach(() => {
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        dialogRef = createFakeDialogRef();
        pending = new Map();
        TestBed.configureTestingModule({
            imports: [EditFileParametersDialogComponent],
            providers: [
                // Icons load their SVG over HTTP.
                provideHttpClient(),
                provideHttpClientTesting(),
                {
                    provide: DialogRef,
                    useValue: dialogRef,
                },
                {
                    provide: DIALOG_DATA,
                    useValue: {
                        ragId: 5,
                        collectionId: 2,
                        ragDocumentId: OPEN_DOCUMENT_ID,
                        allDocumentIds: [OPEN_DOCUMENT_ID, 12],
                    },
                },
                {
                    provide: NaiveRagDocumentsStorageService,
                    useValue: {
                        documents: signal([DOCUMENT]),
                        setPendingFields: (documentId: number, patch: unknown) => pending.set(documentId, patch),
                    },
                },
                { provide: PermissionsService, useValue: { can: () => true } },
                { provide: ToastService, useValue: { error: vi.fn() } },
            ],
        });
        TestBed.overrideComponent(EditFileParametersDialogComponent, {
            remove: { imports: [DocumentConfigComponent, DocumentChunksSectionComponent] },
            add: { imports: [DocumentConfigStubComponent, DocumentChunksSectionStubComponent] },
        });
        fixture = TestBed.createComponent(EditFileParametersDialogComponent);
        fixture.detectChanges();
    });

    afterEach(() => vi.unstubAllGlobals());

    it.each<[string, () => void]>([
        [
            'the close button',
            () =>
                (fixture.nativeElement as HTMLElement)
                    .querySelector<HTMLButtonElement>('[data-test="dialog-shell-close-button"] button')!
                    .click(),
        ],
        [
            'Escape',
            () => dialogRef.keydownEvents.next(new KeyboardEvent('keydown', { key: 'Escape', cancelable: true })),
        ],
    ])("keeps the open file's unsaved strategy pending and closes with its id on %s", (_case, dismiss) => {
        // A strategy switch is not a form value change, so only closing records it.
        fixture.debugElement
            .query((element) => element.name === 'app-document-config')
            .injector.get(DocumentConfigStubComponent)
            .selectedStrategy.set(NaiveRagChunkStrategy.MARKDOWN);

        dismiss();

        expect(pending.get(OPEN_DOCUMENT_ID)).toMatchObject({ chunk_strategy: NaiveRagChunkStrategy.MARKDOWN });
        expect(closeResults(dialogRef.close)).toEqual([OPEN_DOCUMENT_ID]);
    });
});
