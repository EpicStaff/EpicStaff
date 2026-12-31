import { DOCUMENT } from '@angular/common';
import {
    afterNextRender,
    AfterViewInit,
    ChangeDetectionStrategy,
    Component,
    computed,
    DestroyRef,
    effect,
    ElementRef,
    inject,
    Injector,
    input,
    model,
    OnInit,
    signal,
    untracked,
    viewChild,
} from '@angular/core';
import { takeUntilDestroyed, toObservable, toSignal } from '@angular/core/rxjs-interop';
import { FormControl, ReactiveFormsModule, Validators } from '@angular/forms';
import { FileUploaderComponent, HelpTooltipComponent, ValidationErrorsComponent } from '@shared/components';
import { HasEntityActionDirective } from '@shared/directives';
import { notWhitespaceValidator } from '@shared/form-validators';
import { ActionCode, ResourceCode } from '@shared/models';
import { canOnEntity, isFocusLost } from '@shared/utils';
import {
    catchError,
    debounceTime,
    distinctUntilChanged,
    EMPTY,
    filter,
    map,
    Observable,
    of,
    startWith,
    Subject,
    switchMap,
} from 'rxjs';

import { PermissionsService } from '../../../../../../../services/auth/permissions.service';
import { ToastService } from '../../../../../../../services/notifications';
import { CREATE_KNOWLEDGE_TOUR_ANCHORS } from '../../../../../../create-knowledge-tour/create-knowledge-tour-anchors';
import { COLLECTION_DESCRIPTION_MAX_LENGTH, FILE_TYPES } from '../../../../../constants/constants';
import { isValidListDocument } from '../../../../../helpers/is-valid-list-document.util';
import { CreateCollectionDtoResponse } from '../../../../../models/collection.model';
import { DisplayedListDocument } from '../../../../../models/document.model';
import { CollectionsStorageService } from '../../../../../services/collections-storage.service';
import { DocumentsApiService } from '../../../../../services/documents-api.service';
import { DocumentsStorageService } from '../../../../../services/documents-storage.service';
import { FileListService } from '../../../../../services/files-list.service';
import { UploadLimitsStorageService } from '../../../../../services/upload-limits-storage.service';
import { DocumentContentEditorComponent } from '../../../../document-content-editor/document-content-editor.component';
import { FilesListComponent } from './files-list/files-list.component';

interface PreviewState {
    blob: Blob | null;
    fileName: string;
}

@Component({
    selector: 'app-step-upload-files',
    templateUrl: './step-upload-files.component.html',
    styleUrls: ['./step-upload-files.component.scss'],
    imports: [
        HelpTooltipComponent,
        ReactiveFormsModule,
        FileUploaderComponent,
        FilesListComponent,
        DocumentContentEditorComponent,
        ValidationErrorsComponent,
        HasEntityActionDirective,
    ],
    changeDetection: ChangeDetectionStrategy.OnPush,
})
export class StepUploadFilesComponent implements OnInit, AfterViewInit {
    private destroyRef = inject(DestroyRef);
    private collectionsStorageService = inject(CollectionsStorageService);
    private documentsStorageService = inject(DocumentsStorageService);
    private documentsApiService = inject(DocumentsApiService);
    private fileListService = inject(FileListService);
    private readonly toastService = inject(ToastService);
    private readonly permissions = inject(PermissionsService);
    private readonly uploadLimitsStorage = inject(UploadLimitsStorageService);

    /** One-line size-cap hint for the drop area; null when the limits are unknown. */
    protected readonly uploadLimitsHint = this.uploadLimitsStorage.knowledgeUploadLimitHint;

    collectionName: FormControl = new FormControl('', [
        Validators.required,
        notWhitespaceValidator(),
        Validators.maxLength(255),
    ]);
    description: FormControl = new FormControl('', [Validators.maxLength(COLLECTION_DESCRIPTION_MAX_LENGTH)]);
    private readonly descriptionTa = viewChild<ElementRef<HTMLTextAreaElement>>('descriptionTa');
    private readonly fileUploader = viewChild(FileUploaderComponent);
    private readonly contentEditor = viewChild(DocumentContentEditorComponent);
    private readonly injector = inject(Injector);
    private readonly document = inject(DOCUMENT);
    private hadDocuments = false;
    collection = input.required<CreateCollectionDtoResponse>();
    /** Uploading, removing and renaming edit the collection. */
    protected readonly canEditCollection = computed(() =>
        canOnEntity(this.collection(), ActionCode.Update, this.permissions, ResourceCode.KnowledgeSources)
    );
    documents = model<DisplayedListDocument[]>([]);
    initialDocumentId = input<number | undefined>(undefined);
    selectedDocument = signal<DisplayedListDocument | null>(null);

    private readonly nameSave$ = new Subject<{ id: number; body: { collection_name: string } }>();

    previewState = toSignal(
        toObservable(this.selectedDocument).pipe(
            switchMap((doc): Observable<PreviewState> => {
                if (!doc?.document_id) return of({ blob: null, fileName: '' });
                return this.documentsApiService.previewDocumentBlob(doc.document_id).pipe(
                    map((blob) => ({ blob, fileName: doc.file_name })),
                    startWith({ blob: null, fileName: doc.file_name }),
                    catchError(() => of({ blob: null, fileName: doc.file_name }))
                );
            })
        ),
        { initialValue: { blob: null, fileName: '' } as PreviewState }
    );

    constructor() {
        effect(() => {
            const id = this.initialDocumentId();
            if (!id || this.selectedDocument()) return;
            const doc = this.documents().find((d) => d.document_id === id);
            if (doc) this.selectedDocument.set(doc);
        });

        // A deleted document leaves the preview and the editor, so nothing is saved to it.
        effect(() => {
            const selectedId = this.selectedDocument()?.document_id;
            if (selectedId && !this.documents().some((document) => document.document_id === selectedId)) {
                this.selectedDocument.set(null);
            }
        });

        effect(() => {
            const collectionId = this.collection().collection_id;
            const realDocs = this.documentsStorageService
                .documents()
                .filter((d) => d.source_collection === collectionId)
                .map((d) => ({
                    ...d,
                    isValidType: true,
                    isValidSize: true,
                    isNonEmpty: true,
                }));
            const uploading = this.documentsStorageService
                .uploadingDocuments()
                .filter((d) => d.source_collection === collectionId);

            // Invalid dropped files (wrong type/size, empty) never reach uploadDocuments, so they
            // only ever exist in this signal's own prior state — carry them forward or this
            // rebuild (re-triggered by any upload anywhere finishing, not just this collection's)
            // silently wipes them instead of leaving them visible with their error state.
            const invalidLocal = untracked(() => this.documents().filter((d) => !isValidListDocument(d)));

            this.documents.set([...realDocs, ...uploading, ...invalidLocal]);
        });

        // Removing the last file swaps the list (and its focused Remove button) for the file picker: focus it.
        effect(() => {
            const hasDocuments = this.documents().length > 0;
            const emptied = this.hadDocuments && !hasDocuments;
            this.hadDocuments = hasDocuments;
            if (!emptied) return;
            afterNextRender(
                () => {
                    if (isFocusLost(this.document)) this.fileUploader()?.focus();
                },
                { injector: this.injector }
            );
        });

        this.nameSave$
            .pipe(
                switchMap(({ id, body }) =>
                    this.collectionsStorageService.updateCollectionById(id, body).pipe(
                        catchError(() => {
                            this.toastService.error('Collection Update failed');
                            return EMPTY;
                        })
                    )
                )
            )
            .subscribe(() => this.toastService.success('Collection Updated'));
    }

    ngOnInit() {
        this.collectionName.setValue(this.collection().collection_name, { emitEvent: false });
        this.description.setValue(this.collection().description ?? '', { emitEvent: false });

        if (this.collection().document_count > 0) {
            this.getCollectionDocuments(this.collection().collection_id);
        }

        this.subscribeToCollectionName();
        this.subscribeToDescription();
    }

    ngAfterViewInit(): void {
        const el = this.descriptionTa()?.nativeElement;
        if (el) this.autoGrow(el);
    }

    autoGrow(textarea: HTMLTextAreaElement): void {
        const maxPx = 128;
        textarea.style.height = 'auto';
        const full = textarea.scrollHeight;
        textarea.style.height = `${Math.min(full, maxPx)}px`;
        textarea.style.overflowY = full > maxPx ? 'auto' : 'hidden';
    }

    private getCollectionDocuments(id: number): void {
        this.documentsStorageService
            .getDocumentsByCollectionId(id)
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe();
    }

    private subscribeToCollectionName() {
        this.collectionName?.valueChanges
            .pipe(
                takeUntilDestroyed(this.destroyRef),
                debounceTime(600),
                distinctUntilChanged(),
                filter(() => this.collectionName.valid)
            )
            .subscribe((collection_name: string) => {
                const id = this.collection().collection_id;
                this.nameSave$.next({ id, body: { collection_name } });
            });
    }

    private subscribeToDescription() {
        this.description.valueChanges
            .pipe(
                takeUntilDestroyed(this.destroyRef),
                debounceTime(400),
                map((description: string) => description.trim()),
                distinctUntilChanged(),
                filter(() => this.description.valid),
                switchMap((description: string) => {
                    const id = this.collection().collection_id;
                    return this.collectionsStorageService.updateCollectionById(id, { description }).pipe(
                        catchError(() => {
                            this.toastService.error('Collection Update failed');
                            return EMPTY;
                        })
                    );
                })
            )
            .subscribe(() => this.toastService.success('Collection Updated'));
    }

    /** Resolves true when the step may be left: no unsaved edit, or the user agreed to drop it. */
    confirmLeave(): Observable<boolean> {
        return this.contentEditor()?.confirmDiscard() ?? of(true);
    }

    /** Shows another document, once an unsaved edit of the current one is dropped or there is none. */
    selectDocument(document: DisplayedListDocument): void {
        if (document === this.selectedDocument()) return;
        this.confirmLeave()
            .pipe(filter(Boolean), takeUntilDestroyed(this.destroyRef))
            .subscribe(() => this.selectedDocument.set(document));
    }

    /** Fetches the selected document's preview and the collection's file sizes again, after its content changed. */
    reloadSelectedDocument(): void {
        this.selectedDocument.update((document) => (document ? { ...document } : document));
        this.getCollectionDocuments(this.collection().collection_id);
    }

    onFilesUpload(files: FileList): void {
        const collectionId = this.collection().collection_id;
        const maxFileBytes = this.uploadLimitsStorage.maxKnowledgeFileBytes();
        // 1: filter duplicates by file name
        const filteredByName = this.fileListService.filterDuplicatesByName(files, this.documents());
        // 2: transform File[] to DisplayedListDocument[]
        const transformed = this.fileListService.transformFilesToDisplayedDocuments(
            filteredByName,
            collectionId,
            maxFileBytes
        );
        // 3: display both valid and invalid files
        this.documents.update((d) => [...d, ...transformed]);
        // 4: filter valid files for upload to backend
        const toUpload = this.fileListService.filterValidFiles(filteredByName, maxFileBytes);
        if (!toUpload.length) {
            return;
        }
        // 5: upload filtered and valid files to backend (no takeUntilDestroyed to keep uploading on dialog close/step switch)
        const placeholders = transformed.filter(isValidListDocument);
        this.documentsStorageService.uploadDocuments(collectionId, toUpload, placeholders).subscribe();
    }

    protected readonly FILE_TYPES = FILE_TYPES;
    protected readonly ActionCode = ActionCode;
    protected readonly ResourceCode = ResourceCode;
    protected readonly CREATE_KNOWLEDGE_TOUR_ANCHORS = CREATE_KNOWLEDGE_TOUR_ANCHORS;
}
