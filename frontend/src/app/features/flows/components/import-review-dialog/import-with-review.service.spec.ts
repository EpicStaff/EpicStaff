import { Dialog } from '@angular/cdk/dialog';
import { TestBed } from '@angular/core/testing';
import { firstValueFrom, Observable, of, toArray } from 'rxjs';

import {
    ImportReviewDialogCloseResult,
    ImportReviewDialogData,
    InspectResult,
    ReviewItem,
} from '../../../../core/models/review-item.model';
import { ToastService } from '../../../../services/notifications';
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
    let warning: ReturnType<typeof vi.fn>;

    beforeEach(() => {
        reviewDialog = new ReviewDialogThatImports();
        warning = vi.fn();
        TestBed.configureTestingModule({
            providers: [
                { provide: Dialog, useValue: reviewDialog },
                { provide: ToastService, useValue: { warning, error: vi.fn(), success: vi.fn() } },
            ],
        });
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

    describe('the entries the server left out', () => {
        const entry = (fields: object): object => ({
            entity_type: 'LLMConfig',
            entity_id: 1,
            name: 'My Claude',
            reason: 'provider_unavailable',
            provider_name: 'xyz',
            ...fields,
        });

        function importLeavingOut(skipped: object[] | undefined, reviewItems: ReviewItem[] = []): Promise<unknown[]> {
            return importedBy(jsonExport(), {
                ...config({ archive: false, reviewItems }),
                importFile: () => of({ skipped }),
            });
        }

        it.each([
            {
                rule: 'names every entry with its type, name and provider',
                skipped: [entry({}), entry({ entity_type: 'LLMModel', name: 'claude-x' })],
                text: 'LLM config "My Claude" (provider "xyz" is not available), LLM model "claude-x" (provider "xyz" is not available)',
            },
            {
                rule: 'says so when the file names no provider',
                skipped: [entry({ provider_name: null })],
                text: 'LLM config "My Claude" (its provider is not available)',
            },
            {
                rule: 'tells a switched-off feature from a type no longer supported',
                skipped: [
                    entry({ reason: 'disabled', provider_name: undefined }),
                    entry({ reason: 'unsupported', provider_name: undefined }),
                ],
                text: 'LLM config "My Claude" (its feature is turned off on this server), LLM config "My Claude" (no longer supported)',
            },
            {
                rule: 'shows only the type of an entry without a name',
                skipped: [entry({ name: null })],
                text: 'LLM config (provider "xyz" is not available)',
            },
            {
                rule: 'lists five entries and counts the rest',
                skipped: ['a', 'b', 'c', 'd', 'e', 'f', 'g'].map((name) => entry({ name, provider_name: null })),
                text:
                    ['a', 'b', 'c', 'd', 'e']
                        .map((name) => `LLM config "${name}" (its provider is not available)`)
                        .join(', ') + ' and 2 more',
            },
        ])('are listed in one warning, which $rule', async ({ skipped, text }) => {
            await importLeavingOut(skipped);

            expect(warning.mock.calls).toEqual([[`Not imported: ${text}`, 15000, 'bottom-right', { fullText: true }]]);
        });

        it('are listed once after a reviewed import too', async () => {
            await importLeavingOut([entry({})], [CODE_TO_REVIEW]);

            expect(reviewDialog.opened).toBe(1);
            expect(warning).toHaveBeenCalledOnce();
        });

        it.each([{ skipped: [] }, { skipped: undefined }])('show no warning for $skipped', async ({ skipped }) => {
            await importLeavingOut(skipped);

            expect(warning).not.toHaveBeenCalled();
        });
    });
});
