import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { provideHttpClient } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { Component, forwardRef, input, signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { ConfirmationDialogService, ConfirmationResult } from '@shared/components';
import { Observable, of } from 'rxjs';

import { PermissionsService } from '../../../../../services/auth/permissions.service';
import { ToastService } from '../../../../../services/notifications';
import {
    createFakeDialogRef,
    FakeDialogRef,
} from '../../../../../shared/components/dialog-shell/testing/fake-dialog-ref';
import { CollectionsStorageService } from '../../../services/collections-storage.service';
import { IndexingConfirmationDialogService } from '../../../services/indexing-confirmation-dialog.service';
import { KnowledgeSourcesPollingService } from '../../../services/knowledge-sources-polling.service';
import { NaiveRagDocumentsStorageService } from '../../../services/naive-rag-documents-storage.service';
import { RagIndexingService } from '../../../services/rag-indexing.service';
import { NaiveRagConfigurationComponent } from '../../naive-rag-configuration/naive-rag-configuration.component';
import { NaiveRagConfigurationDialog } from './naive-rag-configuration-dialog.component';

// jsdom has no ResizeObserver; the overflow tooltips of the shell and its buttons only need it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

/** The document table, reduced to whether it holds edits that are not saved yet. */
@Component({
    selector: 'app-naive-rag-configuration',
    template: '',
    providers: [
        { provide: NaiveRagConfigurationComponent, useExisting: forwardRef(() => NaiveRagConfigurationStubComponent) },
    ],
})
class NaiveRagConfigurationStubComponent {
    readonly naiveRagId = input.required<number>();
    readonly collectionId = input.required<number>();
    readonly hasUnsavedChanges = signal(false);
    readonly filteredAndCheckedDocIds = signal<number[]>([]);
}

describe('NaiveRagConfigurationDialog closing', () => {
    let fixture: ComponentFixture<NaiveRagConfigurationDialog>;
    let dialogRef: FakeDialogRef;
    let confirm: ReturnType<typeof vi.fn<() => Observable<ConfirmationResult>>>;

    beforeEach(() => {
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        dialogRef = createFakeDialogRef();
        confirm = vi.fn<() => Observable<ConfirmationResult>>();
        TestBed.configureTestingModule({
            imports: [NaiveRagConfigurationDialog],
            providers: [
                // Icons load their SVG over HTTP.
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: DialogRef, useValue: dialogRef },
                { provide: DIALOG_DATA, useValue: { ragId: 3, ragType: 'naive', collectionId: 1 } },
                { provide: ToastService, useValue: { error: vi.fn(), success: vi.fn() } },
                { provide: ConfirmationDialogService, useValue: { confirm } },
                { provide: IndexingConfirmationDialogService, useValue: { confirm: vi.fn() } },
                { provide: RagIndexingService, useValue: {} },
                { provide: KnowledgeSourcesPollingService, useValue: {} },
                {
                    provide: CollectionsStorageService,
                    // No loaded collection: its role's permissions decide.
                    useValue: { processingConfigIds: signal(new Set<number>()), findCollection: () => undefined },
                },
                { provide: NaiveRagDocumentsStorageService, useValue: { documents: signal([]) } },
                { provide: PermissionsService, useValue: { can: () => true } },
            ],
        });
        TestBed.overrideComponent(NaiveRagConfigurationDialog, {
            remove: { imports: [NaiveRagConfigurationComponent] },
            add: { imports: [NaiveRagConfigurationStubComponent] },
        });
        fixture = TestBed.createComponent(NaiveRagConfigurationDialog);
        fixture.detectChanges();
    });

    afterEach(() => vi.unstubAllGlobals());

    function editDocuments(): void {
        fixture.debugElement
            .query((element) => element.name === 'app-naive-rag-configuration')
            .injector.get(NaiveRagConfigurationStubComponent)
            .hasUnsavedChanges.set(true);
        fixture.detectChanges();
    }

    const dismissals: [string, () => void][] = [
        [
            'Close',
            () =>
                Array.from((fixture.nativeElement as HTMLElement).querySelectorAll<HTMLButtonElement>('header button'))
                    .find((button) => button.textContent?.trim() === 'Close')!
                    .click(),
        ],
        [
            'Escape',
            () => dialogRef.keydownEvents.next(new KeyboardEvent('keydown', { key: 'Escape', cancelable: true })),
        ],
        ['a backdrop click', () => dialogRef.backdropClick.next(new MouseEvent('click'))],
    ];

    it.each(dismissals)('closes on %s without asking when nothing is unsaved', (_case, dismiss) => {
        dismiss();

        expect(confirm).not.toHaveBeenCalled();
        expect(dialogRef.close).toHaveBeenCalledOnce();
    });

    it.each(dismissals)('asks on %s with unsaved changes and closes only on Leave', (_case, dismiss) => {
        editDocuments();
        confirm.mockReturnValueOnce(of(false));

        dismiss();
        expect(dialogRef.close).not.toHaveBeenCalled();

        confirm.mockReturnValueOnce(of(true));
        dismiss();

        expect(confirm).toHaveBeenCalledTimes(2);
        expect(dialogRef.close).toHaveBeenCalledOnce();
    });
});
