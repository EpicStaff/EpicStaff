import { Dialog } from '@angular/cdk/dialog';
import { TestBed } from '@angular/core/testing';
import { firstValueFrom, Observable, of, toArray } from 'rxjs';

import {
    ImportReviewDialogCloseResult,
    ImportReviewDialogData,
    InspectResult,
    ReviewItem,
} from '../../../../core/models/review-item.model';
import { storedZip } from '../../../../shared/utils/read-export-envelope.testing';
import { ImportWithReviewConfig, ImportWithReviewService } from './import-with-review.service';

const ENVELOPE = JSON.stringify({ main_entity: 'AgentDefinition', version: 1 });
const CODE_TO_REVIEW: ReviewItem = { kind: 'mcp_tool', name: 'Search', transport: 'stdio' };

const jsonExport = (): File => new File([ENVELOPE], 'agents.json', { type: 'application/json' });
const archiveExport = (): File => storedZip('agents.zip', { 'export.json': ENVELOPE });

/** Stands in for the review dialog: the user presses Import, and the dialog closes with what the import emitted. */
class ReviewDialogThatImports {
    opened = 0;

    open(
        _component: unknown,
        config: { data: ImportReviewDialogData }
    ): { closed: Observable<ImportReviewDialogCloseResult> } {
        this.opened++;
        return {
            closed: new Observable((subscriber) => {
                config.data.importFn().subscribe((result) => {
                    subscriber.next({ action: 'imported', result });
                    subscriber.complete();
                });
            }),
        };
    }
}

describe('ImportWithReviewService', () => {
    let service: ImportWithReviewService;
    let reviewDialog: ReviewDialogThatImports;

    beforeEach(() => {
        reviewDialog = new ReviewDialogThatImports();
        TestBed.configureTestingModule({ providers: [{ provide: Dialog, useValue: reviewDialog }] });
        service = TestBed.inject(ImportWithReviewService);
    });

    /** A config whose importers answer with their own name, so the result tells which one imported the file. */
    function config(options: { archive: boolean; reviewItems?: ReviewItem[] }): ImportWithReviewConfig {
        const inspection: InspectResult = { review_items: options.reviewItems ?? [] };
        return {
            entityLabel: 'agent',
            entityLabelPlural: 'agents',
            inspect: () => of(inspection),
            importFile: () => of('import'),
            importArchive: options.archive ? () => of('import job') : undefined,
            accept: '.json,.zip',
        };
    }

    const importedBy = (file: File, importConfig: ImportWithReviewConfig): Promise<unknown[]> =>
        firstValueFrom(service.importFile(file, importConfig).pipe(toArray()));

    it('imports an archive through the archive importer, reviewed or not, and anything else through the file importer', async () => {
        expect(await importedBy(archiveExport(), config({ archive: true }))).toEqual(['import job']);
        expect(await importedBy(jsonExport(), config({ archive: true }))).toEqual(['import']);
        expect(await importedBy(archiveExport(), config({ archive: false }))).toEqual(['import']);
        expect(reviewDialog.opened).toBe(0);

        const reviewed = await importedBy(archiveExport(), config({ archive: true, reviewItems: [CODE_TO_REVIEW] }));

        expect(reviewDialog.opened).toBe(1);
        expect(reviewed).toEqual(['import job']);
    });
});
