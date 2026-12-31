import { Dialog } from '@angular/cdk/dialog';
import { HttpErrorResponse } from '@angular/common/http';
import { TestBed } from '@angular/core/testing';
import { ConfirmationDialogService } from '@shared/components';
import { SecretsStorageService } from '@shared/services';
import { firstValueFrom, Observable, of, Subject, throwError, toArray } from 'rxjs';

import { ImportResult } from '../../../../core/models/import-result.model';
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
const CODE_TO_REVIEW: ReviewItem = { kind: 'mcp_tool', name: 'Search', transport: 'stdio', secret_names: [] };

const jsonExport = (): File => new File([ENVELOPE], 'agents.json', { type: 'application/json' });
const archiveExport = (): File => storedZip('agents.zip', { 'export.json': ENVELOPE });

/** Stands in for the review dialog: the user presses Import, and the dialog closes with what the import emitted. */
class ReviewDialogThatImports {
    opened = 0;
    secretNames: string[] = [];

    open(
        _component: unknown,
        config: { data: ImportReviewDialogData }
    ): { closed: Observable<ImportReviewDialogCloseResult> } {
        this.opened++;
        this.secretNames = config.data.secretNames;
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
    let toast: { warning: ReturnType<typeof vi.fn>; error: ReturnType<typeof vi.fn> };
    let confirmationDialog: { confirm: ReturnType<typeof vi.fn> };
    /** The reload of the cached secrets list an import that created secrets starts; completes when the test says. */
    let secretsReload: Subject<void>;
    let reloadSecrets: ReturnType<typeof vi.fn>;

    beforeEach(() => {
        reviewDialog = new ReviewDialogThatImports();
        toast = { warning: vi.fn(), error: vi.fn() };
        confirmationDialog = { confirm: vi.fn() };
        secretsReload = new Subject<void>();
        reloadSecrets = vi.fn(() => secretsReload);
        TestBed.configureTestingModule({
            providers: [
                { provide: Dialog, useValue: reviewDialog },
                { provide: ToastService, useValue: toast },
                { provide: ConfirmationDialogService, useValue: confirmationDialog },
                { provide: SecretsStorageService, useValue: { reloadIfLoaded: reloadSecrets } },
            ],
        });
        service = TestBed.inject(ImportWithReviewService);
    });

    /** A config whose importers answer with their own name, so the result tells which one imported the file. */
    function config(options: {
        archive: boolean;
        reviewItems?: ReviewItem[];
        secrets?: Partial<InspectResult>;
        importFile?: () => Observable<unknown>;
    }): ImportWithReviewConfig {
        const inspection: InspectResult = {
            review_items: options.reviewItems ?? [],
            secret_names: [],
            secret_outcomes: {},
            creates_missing_secrets: false,
            ...options.secrets,
        };
        return {
            entityLabel: 'agent',
            entityLabelPlural: 'agents',
            inspect: () => of(inspection),
            importFile: options.importFile ?? (() => of('import')),
            importArchive: options.archive ? () => of('import job') : undefined,
            accept: '.json,.zip',
        };
    }

    function finishSecretsReload(): void {
        secretsReload.next();
        secretsReload.complete();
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

    it("hands the review the file's secret names when the user may not learn their outcomes", async () => {
        const secrets = { secret_names: ['BOT_KEY'], secret_outcomes: null };

        await importedBy(jsonExport(), config({ archive: false, reviewItems: [CODE_TO_REVIEW], secrets }));

        expect(reviewDialog.secretNames).toEqual(['BOT_KEY']);
    });

    describe('the secrets the import created or left unbound', () => {
        const SECRET_CREATED: ImportResult = {
            Secret: {
                total: 1,
                created: { count: 1, items: [{ id: 11, name: 'OPENAI_KEY' }] },
                reused: { count: 0, items: [] },
            },
        };
        const SECRET_REUSED: ImportResult = {
            Secret: {
                total: 1,
                created: { count: 0, items: [] },
                reused: { count: 1, items: [{ id: 5, name: 'GITHUB_TOKEN' }] },
            },
            missing_secrets: [],
        };
        const SECRET_LEFT_UNBOUND: ImportResult = {
            missing_secrets: [
                {
                    entity_type: 'PythonNode',
                    name: 'Fetch',
                    field: 'python_code',
                    secret_name: 'SLACK_TOKEN',
                    reason: 'not_found',
                },
            ],
        };

        const warnings = (): string[] => toast.warning.mock.calls.map(([message]) => message as string);

        it.each([
            { path: 'directly', reviewItems: [] },
            { path: 'after the review', reviewItems: [CODE_TO_REVIEW] },
        ])(
            'are told in one warning, and the result is emitted only after the secrets list reloaded, when imported $path',
            async ({ reviewItems }) => {
                const result: ImportResult = { ...SECRET_CREATED, ...SECRET_LEFT_UNBOUND };
                const emitted: unknown[] = [];

                service
                    .importFile(jsonExport(), config({ archive: false, reviewItems, importFile: () => of(result) }))
                    .subscribe((value) => emitted.push(value));
                // The file is read asynchronously; the import has answered once the secrets reload has started.
                await vi.waitFor(() => expect(reloadSecrets).toHaveBeenCalled());

                expect(emitted).toEqual([]);
                expect(warnings()).toEqual([]);

                finishSecretsReload();

                expect(emitted).toEqual([result]);
                expect(warnings()).toHaveLength(1);
                expect(warnings()[0]).toContain('OPENAI_KEY');
                expect(warnings()[0]).toContain('SLACK_TOKEN');
                expect(toast.error).not.toHaveBeenCalled();
            }
        );

        it('are told for secrets left unbound alone', async () => {
            const emitted = await importedBy(
                jsonExport(),
                config({ archive: false, importFile: () => of(SECRET_LEFT_UNBOUND) })
            );

            expect(emitted).toEqual([SECRET_LEFT_UNBOUND]);
            expect(warnings()).toHaveLength(1);
            expect(warnings()[0]).toContain('SLACK_TOKEN');
        });

        it.each<{ result: string; value: unknown }>([
            { result: 'an empty missing list', value: { missing_secrets: [] } },
            // A reused secret already holds its value: nothing to warn about, nothing to reload.
            { result: 'only reused secrets', value: SECRET_REUSED },
            { result: 'no secret lists', value: { PythonCodeTool: { total: 1 } } },
            { result: 'a result that is not an object', value: 'import job' },
        ])('show no warning for $result, and the result is emitted at once', async ({ value }) => {
            const emitted = await importedBy(jsonExport(), config({ archive: false, importFile: () => of(value) }));

            expect(emitted).toEqual([value]);
            expect(warnings()).toEqual([]);
            expect(reloadSecrets).not.toHaveBeenCalled();
        });
    });

    describe('a refused import', () => {
        const refusal = (code: string): HttpErrorResponse =>
            new HttpErrorResponse({
                status: 403,
                error: { type: 'client_error', errors: [{ code, detail: 'Refused.', attr: null, context: null }] },
            });

        it.each([
            { refusal: 'code that reads secrets', code: 'code_with_secrets_requires_secrets_use_permission' },
            { refusal: 'trigger nodes', code: 'flow_with_trigger_nodes_requires_use_permission' },
        ])('over $refusal is explained in a dialog, emits nothing and shows no error toast', async ({ code }) => {
            const emitted = await importedBy(
                jsonExport(),
                config({ archive: false, importFile: () => throwError(() => refusal(code)) })
            );

            expect(emitted).toEqual([]);
            expect(confirmationDialog.confirm).toHaveBeenCalledTimes(1);
            expect(toast.error).not.toHaveBeenCalled();
        });

        it('for any other reason shows an error toast and no refusal dialog', async () => {
            const emitted = await importedBy(
                jsonExport(),
                config({ archive: false, importFile: () => throwError(() => refusal('permission_denied')) })
            );

            expect(emitted).toEqual([]);
            expect(toast.error).toHaveBeenCalledTimes(1);
            expect(confirmationDialog.confirm).not.toHaveBeenCalled();
        });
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

            expect(toast.warning.mock.calls).toEqual([
                [`Not imported: ${text}`, 15000, 'bottom-right', { fullText: true }],
            ]);
        });

        it('are listed once after a reviewed import too', async () => {
            await importLeavingOut([entry({})], [CODE_TO_REVIEW]);

            expect(reviewDialog.opened).toBe(1);
            expect(toast.warning).toHaveBeenCalledOnce();
        });

        it('are told before the secrets the same import created', async () => {
            const result = {
                skipped: [entry({})],
                Secret: {
                    total: 1,
                    created: { count: 1, items: [{ id: 11, name: 'OPENAI_KEY' }] },
                    reused: { count: 0, items: [] },
                },
            };
            const imported = importedBy(jsonExport(), config({ archive: false, importFile: () => of(result) }));
            await vi.waitFor(() => expect(reloadSecrets).toHaveBeenCalled());
            finishSecretsReload();

            expect(await imported).toEqual([result]);
            expect(toast.warning.mock.calls.map(([message]) => message)).toEqual([
                expect.stringContaining('My Claude'),
                expect.stringContaining('OPENAI_KEY'),
            ]);
        });

        it.each([{ skipped: [] }, { skipped: undefined }])('show no warning for $skipped', async ({ skipped }) => {
            await importLeavingOut(skipped);

            expect(toast.warning).not.toHaveBeenCalled();
        });
    });
});
