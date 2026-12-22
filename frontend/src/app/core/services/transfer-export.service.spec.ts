import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';

import { ConfigService } from '../../services/config';
import { ToastService } from '../../services/notifications';
import { TransferJob } from '../models/transfer-job.model';
import { TransferExportService } from './transfer-export.service';
import { TransferJobsService } from './transfer-jobs.service';

const EXPORT_JOBS_URL = '/api/source-collections/export-jobs/';
const JOB_URL = '/api/transfer-jobs/job-1/';
const TICKET_URL = '/api/transfer-jobs/job-1/download-ticket/';
const DOWNLOAD_URL = '/api/transfer-jobs/job-1/download/?ticket=t-1';

function completedExport(overrides: Partial<TransferJob> = {}): TransferJob {
    return {
        id: 'job-1',
        kind: 'export',
        main_entity: 'SourceCollection',
        status: 'completed',
        display_name: 'Handbook',
        file_name: 'collections.zip',
        result: { excluded: [] },
        error: null,
        created_at: '2026-11-06T10:00:00Z',
        finished_at: '2026-11-06T10:01:00Z',
        expires_at: null,
        ...overrides,
    } as TransferJob;
}

describe('TransferExportService', () => {
    let service: TransferExportService;
    let httpMock: HttpTestingController;
    let clicks: string[];
    let toastError: ReturnType<typeof vi.fn>;
    let toastSuccess: ReturnType<typeof vi.fn>;

    beforeEach(() => {
        clicks = [];
        toastError = vi.fn();
        toastSuccess = vi.fn();
        vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) {
            clicks.push(this.href);
        });
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: '/api/' } },
                { provide: ToastService, useValue: { error: toastError, success: toastSuccess, warning: vi.fn() } },
            ],
        });
        service = TestBed.inject(TransferExportService);
        httpMock = TestBed.inject(HttpTestingController);
    });

    afterEach(() => {
        httpMock.verify();
        vi.restoreAllMocks();
    });

    async function finishJob(job: TransferJob = completedExport()): Promise<void> {
        (await vi.waitFor(() => httpMock.expectOne(JOB_URL))).flush(job);
        httpMock.expectOne(TICKET_URL).flush({ download_url: DOWNLOAD_URL });
    }

    it('downloads the archive of the job the start began once it is ready', async () => {
        const finished: TransferJob[] = [];
        service
            .export(TestBed.inject(TransferJobsService).startExport('pythonCodeTools', { ids: [3] }))
            .subscribe((job) => finished.push(job));

        httpMock
            .expectOne('/api/python-code-tool/export-jobs/')
            .flush({ job_id: 'job-1' }, { status: 202, statusText: 'Accepted' });
        await finishJob(completedExport({ main_entity: 'PythonCodeTool', file_name: 'tools.zip' }));

        expect(clicks).toEqual([expect.stringContaining(DOWNLOAD_URL)]);
        expect(finished.map((job) => job.id)).toEqual(['job-1']);
        expect(toastSuccess.mock.calls.map(([message]) => message)).toEqual([
            'The export of "Handbook" is ready. Its archive is also in Exports and imports.',
        ]);
    });

    it.each([
        [
            'too many unfinished jobs',
            429,
            {
                type: 'client_error',
                errors: [
                    {
                        code: 'too_many_jobs',
                        detail: 'You already have 3 unfinished exports.',
                        attr: null,
                        context: null,
                    },
                ],
            },
            'You already have 3 unfinished exports.',
        ],
        [
            'items that are gone or in another organization',
            404,
            {
                type: 'client_error',
                errors: [
                    {
                        code: 'export_entities_not_found',
                        detail: 'Some entity IDs do not exist',
                        attr: null,
                        context: null,
                    },
                ],
            },
            'Some entity IDs do not exist',
        ],
    ])(
        'shows the reason the server refused to start the export (%s), and completes without a value or a download',
        (_case, status, body, shown) => {
            let completed = false;
            const finished: TransferJob[] = [];
            service.export(TestBed.inject(TransferJobsService).startExport('mcpTools', { ids: [4] })).subscribe({
                next: (job) => finished.push(job),
                complete: () => (completed = true),
            });

            httpMock.expectOne('/api/mcp-tools/export-jobs/').flush(body, { status, statusText: 'Refused' });

            expect(toastError.mock.calls.map(([message]) => message)).toEqual([shown]);
            expect(finished).toEqual([]);
            expect(completed).toBe(true);
            expect(clicks).toEqual([]);
        }
    );

    it('starts no second job for collections already exporting, but does for a wider selection or once finished', async () => {
        service.exportCollections([4]).subscribe();
        const first = httpMock.expectOne(EXPORT_JOBS_URL);

        service.exportCollections([4]).subscribe();
        httpMock.expectNone(EXPORT_JOBS_URL);

        service.exportCollections([4, 5]).subscribe();
        const wider = httpMock.expectOne(EXPORT_JOBS_URL);
        expect(wider.request.body).toEqual({ ids: [4, 5] });
        expect([...service.exportingCollectionIds()]).toEqual([4, 5]);
        wider.flush(
            {
                type: 'client_error',
                errors: [{ code: 'throttled', detail: 'Too many exports.', attr: null, context: null }],
            },
            { status: 429, statusText: 'Too Many Requests' }
        );

        first.flush({ job_id: 'job-1' }, { status: 202, statusText: 'Accepted' });
        await finishJob();
        expect([...service.exportingCollectionIds()]).toEqual([]);

        service.exportCollections([4]).subscribe();
        httpMock.expectOne(EXPORT_JOBS_URL);
    });
});
