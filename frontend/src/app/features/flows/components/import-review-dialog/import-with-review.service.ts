import { Dialog } from '@angular/cdk/dialog';
import { inject, Injectable } from '@angular/core';
import { largeDialogShellConfig } from '@shared/components';
import { SkippedImportToastService } from '@shared/services';
import {
    buildPreviewImportResult,
    exportEnvelopeFile,
    ExportFileFormat,
    ImportFileData,
    readExportEnvelope,
} from '@shared/utils';
import { catchError, EMPTY, from, Observable, of, switchMap, tap } from 'rxjs';

import {
    hasReviewableItems,
    ImportReviewDialogCloseResult,
    InspectResult,
} from '../../../../core/models/review-item.model';
import { describeTransferError } from '../../../../core/services/transfer-jobs.service';
import { ConfigService } from '../../../../services/config';
import { ToastService } from '../../../../services/notifications';
import { ImportReviewDialogComponent } from './import-review-dialog.component';

export interface ImportWithReviewConfig {
    entityLabel: string;
    entityLabelPlural: string;
    inspect: (file: File) => Observable<InspectResult>;
    importFile: (file: File) => Observable<unknown>;
    /**
     * Imports a `.zip` export archive, e.g. as a background job that the observable waits for. A `.zip` goes to
     * `importFile` when left out.
     */
    importArchive?: (file: File) => Observable<unknown>;
    /** The file picker's `accept`; a plain `.json` export when left out. Add `.zip` where the import takes archives. */
    accept?: string;
}

const JSON_EXPORT_ACCEPT = '.json,application/json';

@Injectable({ providedIn: 'root' })
export class ImportWithReviewService {
    private readonly dialog = inject(Dialog);
    private readonly toastService = inject(ToastService);
    private readonly configService = inject(ConfigService);
    private readonly skippedImportToast = inject(SkippedImportToastService);

    public pickAndImport(config: ImportWithReviewConfig): Observable<unknown> {
        return this.pickFile(config.accept ?? JSON_EXPORT_ACCEPT).pipe(
            switchMap((file) => this.importFile(file, config))
        );
    }

    public importFile(file: File, config: ImportWithReviewConfig): Observable<unknown> {
        return from(readExportEnvelope(file)).pipe(
            switchMap(({ format, data }) =>
                this.inspectAndImport(file, data, this.importerFor(format, config), config)
            ),
            catchError((error: unknown) => {
                this.toastService.error(describeTransferError(error, `Failed to read the ${config.entityLabel} file.`));
                return EMPTY;
            }),
            tap((result) => this.skippedImportToast.warnAboutSkipped(result))
        );
    }

    private pickFile(accept: string): Observable<File> {
        return new Observable<File>((subscriber) => {
            const input = document.createElement('input');
            input.type = 'file';
            input.accept = accept;
            input.onchange = () => {
                const file = input.files?.[0];
                if (file) subscriber.next(file);
                subscriber.complete();
            };
            input.addEventListener('cancel', () => subscriber.complete());
            input.click();
        });
    }

    /** How the file the user chose is imported: an archive by `importArchive` where the config has one. */
    private importerFor(format: ExportFileFormat, config: ImportWithReviewConfig): (file: File) => Observable<unknown> {
        return format === 'zip' && config.importArchive ? config.importArchive : config.importFile;
    }

    private inspectAndImport(
        file: File,
        fileData: ImportFileData,
        importFile: (file: File) => Observable<unknown>,
        config: ImportWithReviewConfig
    ): Observable<unknown> {
        // Only the envelope is inspected, so an archive's files stay on the user's machine; the import takes the
        // file the user chose, a `.zip` archive or a plain `.json` export.
        return config.inspect(exportEnvelopeFile(fileData)).pipe(
            switchMap((inspection) => {
                if (!hasReviewableItems(inspection.review_items)) {
                    return importFile(file).pipe(
                        catchError((error: unknown) => {
                            this.toastService.error(
                                describeTransferError(error, `Failed to import ${config.entityLabelPlural}.`)
                            );
                            return EMPTY;
                        })
                    );
                }

                const dialogRef = this.dialog.open<ImportReviewDialogCloseResult>(
                    ImportReviewDialogComponent,
                    largeDialogShellConfig({
                        autoFocus: false,
                        data: {
                            importResult: buildPreviewImportResult(fileData, {
                                isRealtimeEnabled: this.configService.isRealtimeEnabled,
                            }),
                            reviewItems: inspection.review_items,
                            importFn: () => importFile(file),
                        },
                    })
                );

                return dialogRef.closed.pipe(
                    switchMap((closeResult) => (closeResult?.action === 'imported' ? of(closeResult.result) : EMPTY))
                );
            })
        );
    }
}
