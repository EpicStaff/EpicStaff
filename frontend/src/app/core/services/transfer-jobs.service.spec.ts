import { provideHttpClient, withInterceptors } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting, TestRequest } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { Observable } from 'rxjs';

import { ActiveOrgService } from '../../services/auth/active-org.service';
import { PermissionsService } from '../../services/auth/permissions.service';
import { SessionEndService } from '../../services/auth/session-end.service';
import { ConfigService } from '../../services/config';
import { activeOrgInterceptor } from '../interceptors/active-org.interceptor';
import { ImportResult } from '../models/import-result.model';
import { TransferJob, TransferJobKind } from '../models/transfer-job.model';
import type { PartialExportRequest } from './import-export.service';
import {
    DOWNLOAD_FRAME_LIFETIME_MS,
    StartedTransferJob,
    TRANSFER_JOB_MAX_WAIT_MS,
    TRANSFER_JOB_POLL_INTERVAL_MS,
    TRANSFER_JOB_POLL_RETRIES,
    TransferJobsService,
} from './transfer-jobs.service';

const JOB_ID = '0b9c6c0e-5d8e-4a8e-9f0a-1c2d3e4f5a6b';
const JOB_URL = `/api/transfer-jobs/${JOB_ID}/`;
const TICKET_URL = `/api/transfer-jobs/${JOB_ID}/download-ticket/`;
const STARTED_EXPORT: StartedTransferJob = { id: JOB_ID, kind: 'export', orgId: 7 };

function transferJob(overrides: Partial<TransferJob> = {}): TransferJob {
    return {
        id: JOB_ID,
        kind: 'export',
        main_entity: 'Flow',
        status: 'running',
        file_name: null,
        result: null,
        error: null,
        created_at: '2026-11-06T10:00:00Z',
        finished_at: null,
        expires_at: null,
        ...overrides,
    } as TransferJob;
}

interface Outcome<T> {
    values: T[];
    error: Error | null;
    completed: boolean;
}

function observe<T>(source: Observable<T>): Outcome<T> {
    const outcome: Outcome<T> = { values: [], error: null, completed: false };
    source.subscribe({
        next: (value) => outcome.values.push(value),
        error: (error: Error) => (outcome.error = error),
        complete: () => (outcome.completed = true),
    });
    return outcome;
}

describe('TransferJobsService', () => {
    let service: TransferJobsService;
    let httpMock: HttpTestingController;
    let activeOrg: ActiveOrgService;

    function setUp(apiUrl = '/api/'): void {
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(withInterceptors([activeOrgInterceptor])),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl } },
                // A member, not a superadmin: the org pinning must hold for every user.
                { provide: PermissionsService, useValue: { isSuperadmin: false } },
            ],
        });
        service = TestBed.inject(TransferJobsService);
        httpMock = TestBed.inject(HttpTestingController);
        activeOrg = TestBed.inject(ActiveOrgService);
        activeOrg.set(7);
    }

    beforeEach(() => vi.useFakeTimers());

    afterEach(() => {
        httpMock.verify();
        activeOrg.clear();
        vi.useRealTimers();
        vi.restoreAllMocks();
    });

    describe('with the API on the app origin', () => {
        beforeEach(() => setUp());

        function waitForJob(started: StartedTransferJob = STARTED_EXPORT): Outcome<TransferJob> {
            const outcome = observe(service.waitForJob(started));
            // The first poll goes out right away, on the next timer tick.
            vi.advanceTimersByTime(0);
            return outcome;
        }

        it('polls through unfinished states and failed polls until the job completes, emits it once and stops', () => {
            const outcome = waitForJob();

            httpMock.expectOne(JOB_URL).flush(transferJob({ status: 'queued' }));
            vi.advanceTimersByTime(TRANSFER_JOB_POLL_INTERVAL_MS);
            httpMock.expectOne(JOB_URL).flush(null, { status: 502, statusText: 'Bad Gateway' });
            vi.advanceTimersByTime(TRANSFER_JOB_POLL_INTERVAL_MS);
            httpMock.expectOne(JOB_URL).error(new ProgressEvent('error'), { status: 0, statusText: 'Unknown Error' });
            vi.advanceTimersByTime(TRANSFER_JOB_POLL_INTERVAL_MS);
            expect(outcome.values).toEqual([]);

            const completed = transferJob({ status: 'completed', file_name: 'Orders.zip', result: { excluded: [] } });
            httpMock.expectOne(JOB_URL).flush(completed);

            expect(outcome).toEqual({ values: [completed], error: null, completed: true });
            vi.advanceTimersByTime(TRANSFER_JOB_POLL_INTERVAL_MS * 3);
            httpMock.expectNone(JOB_URL);
        });

        it('stops on a failed job with the message the server gave', () => {
            const outcome = waitForJob();

            httpMock.expectOne(JOB_URL).flush(
                transferJob({
                    status: 'failed',
                    error: { code: 'export_failed', message: 'Collection 4 is gone.' },
                })
            );

            expect(outcome.values).toEqual([]);
            expect(outcome.error?.message).toBe('Collection 4 is gone.');
            vi.advanceTimersByTime(TRANSFER_JOB_POLL_INTERVAL_MS * 3);
            httpMock.expectNone(JOB_URL);
        });

        it('starts and polls a job in the organization it started in after the user switches to another', () => {
            const started = observe(service.startExport('collections', { ids: [4] }));
            activeOrg.set(9);

            const start = httpMock.expectOne('/api/source-collections/export-jobs/');
            expect(start.request.method).toBe('POST');
            expect(start.request.body).toEqual({ ids: [4] });
            expect(start.request.headers.get('X-Organization-Id')).toBe('7');
            start.flush({ job_id: JOB_ID }, { status: 202, statusText: 'Accepted' });
            expect(started.values).toEqual([{ id: JOB_ID, kind: 'export', orgId: 7 }]);

            waitForJob(started.values[0]);
            const poll = httpMock.expectOne(JOB_URL);
            expect(poll.request.headers.get('X-Organization-Id')).toBe('7');
            poll.flush(transferJob({ status: 'completed' }));
        });

        /** The query as the server reads it: `+` is a space there. */
        function receivedQuery(request: TestRequest): Record<string, string> {
            return Object.fromEntries(new URL(request.request.urlWithParams, 'http://localhost').searchParams);
        }

        it('uploads the archive as the raw body, with the file name cut to 255 characters and the flow settings', () => {
            const archive = new File(['PK'], `${'x'.repeat(254)}😀😀.zip`);

            const outcome = observe(
                service.startImport('flows', archive, {
                    preserveUuids: true,
                    replaceExisting: true,
                    importLabels: false,
                })
            );

            const request = httpMock.expectOne(
                (candidate) => candidate.url === '/api/graphs/import-jobs/' && candidate.method === 'POST'
            );
            expect(request.request.body).toBe(archive);
            expect(request.request.headers.get('Content-Type')).toBe('application/zip');
            expect(receivedQuery(request)).toEqual({
                // An emoji counts as one character and is never split.
                file_name: `${'x'.repeat(254)}😀`,
                preserve_uuids: 'true',
                replace_existing: 'true',
                import_labels: 'false',
            });
            request.flush({ job_id: JOB_ID }, { status: 202, statusText: 'Accepted' });
            expect(outcome.values).toEqual([{ id: JOB_ID, kind: 'import', orgId: 7 }]);
        });

        it('asks for a download ticket in the organization of the job and has the link download the archive', () => {
            const clickedLinks: HTMLAnchorElement[] = [];
            vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) {
                clickedLinks.push(this);
            });
            // The job started in org 7; the user has switched to org 9 since.
            activeOrg.set(9);
            const outcome = observe(service.downloadExport(STARTED_EXPORT, 'Orders.zip'));

            const ticketRequest = httpMock.expectOne(TICKET_URL);
            expect(ticketRequest.request.method).toBe('POST');
            expect(ticketRequest.request.headers.get('X-Organization-Id')).toBe('7');
            ticketRequest.flush({ download_url: `/api/transfer-jobs/${JOB_ID}/download/?ticket=t-1` });

            expect(outcome.completed).toBe(true);
            expect(clickedLinks.map((link) => [link.href, link.download])).toEqual([
                [new URL(`/api/transfer-jobs/${JOB_ID}/download/?ticket=t-1`, document.baseURI).href, 'Orders.zip'],
            ]);
        });
        it.each<[TransferJobKind, string]>([
            [
                'export',
                'The export is taking longer than usual and is still running on the server. Download it from Exports ' +
                    'and imports once it is ready.',
            ],
            [
                'import',
                'The import is taking longer than usual and is still running on the server. Check the list again in ' +
                    'a few minutes before you import the file again, so it is not imported twice.',
            ],
        ])('gives up on an %s still running after the longest wait, saying it still runs', (kind, message) => {
            const outcome = waitForJob({ ...STARTED_EXPORT, kind });

            for (let waited = 0; waited < TRANSFER_JOB_MAX_WAIT_MS; waited += TRANSFER_JOB_POLL_INTERVAL_MS) {
                httpMock.match(JOB_URL).forEach((request) => request.flush(transferJob({ status: 'running' })));
                expect(outcome.error).toBeNull();
                vi.advanceTimersByTime(TRANSFER_JOB_POLL_INTERVAL_MS);
            }
            httpMock.match(JOB_URL).forEach((request) => expect(request.cancelled).toBe(true));

            expect(outcome.values).toEqual([]);
            expect(outcome.error?.message).toBe(message);
        });

        it('gives up once the server keeps failing', () => {
            const outcome = waitForJob();

            for (let attempt = 0; attempt < TRANSFER_JOB_POLL_RETRIES; attempt++) {
                httpMock.expectOne(JOB_URL).flush(null, { status: 502, statusText: 'Bad Gateway' });
                expect(outcome.error).toBeNull();
                vi.advanceTimersByTime(TRANSFER_JOB_POLL_INTERVAL_MS);
            }
            httpMock.expectOne(JOB_URL).flush(null, { status: 502, statusText: 'Bad Gateway' });

            expect(outcome.error).toMatchObject({ status: 502 });
            vi.advanceTimersByTime(TRANSFER_JOB_POLL_INTERVAL_MS * 3);
            httpMock.expectNone(JOB_URL);
        });

        it.each([
            [404, 'Not Found'],
            [403, 'Forbidden'],
        ])('ends the wait at once on a %s, which a retry would not change', (status, statusText) => {
            const outcome = waitForJob();

            httpMock.expectOne(JOB_URL).flush(null, { status, statusText });

            expect(outcome.error).toMatchObject({ status });
            vi.advanceTimersByTime(TRANSFER_JOB_POLL_INTERVAL_MS * 3);
            httpMock.expectNone(JOB_URL);
        });

        it('stops waiting, with no value and no error, when the user signs out', () => {
            const outcome = waitForJob();
            httpMock.expectOne(JOB_URL).flush(transferJob({ status: 'running' }));
            vi.advanceTimersByTime(TRANSFER_JOB_POLL_INTERVAL_MS);
            const pendingPoll = httpMock.expectOne(JOB_URL);

            TestBed.inject(SessionEndService).notifyEnded();

            expect(pendingPoll.cancelled).toBe(true);
            expect(outcome).toEqual({ values: [], error: null, completed: true });
            vi.advanceTimersByTime(TRANSFER_JOB_POLL_INTERVAL_MS * 3);
            httpMock.expectNone(JOB_URL);
        });

        it("emits the finished import's summary", () => {
            const summary: ImportResult = {
                SourceCollection: {
                    total: 1,
                    created: { count: 1, items: [{ id: 3, name: 'Handbook' }] },
                    reused: { count: 0, items: [] },
                },
            };
            const outcome = observe(service.waitForImport({ id: JOB_ID, kind: 'import', orgId: 7 }));
            vi.advanceTimersByTime(0);

            httpMock.expectOne(JOB_URL).flush(transferJob({ kind: 'import', status: 'completed', result: summary }));

            expect(outcome).toEqual({ values: [summary], error: null, completed: true });
        });

        it.each([
            ['flows', { ids: [1], include_knowledge: true }, '/api/graphs/export-jobs/'],
            ['pythonCodeTools', { ids: [3] }, '/api/python-code-tool/export-jobs/'],
            ['mcpTools', { ids: [4] }, '/api/mcp-tools/export-jobs/'],
            ['auditFilterPresets', { ids: [5] }, '/api/audit-filter-presets/export-jobs/'],
            ['sessions', { ids: [6], export_format: 'csv' }, '/api/sessions/export-jobs/'],
            [
                'classificationDecisionTables',
                { ids: [7], export_format: 'json' },
                '/api/classification-decision-table-node/export-jobs/',
            ],
            ['agentDefinitions', { ids: [8], include_knowledge: false }, '/api/agent-definitions/export-jobs/'],
        ] as const)('starts a %s export with its body at %s', (target, body, url) => {
            observe(service.startExport(target, body as never));

            const start = httpMock.expectOne(url);
            expect(start.request.method).toBe('POST');
            expect(start.request.body).toEqual(body);
            start.flush({ job_id: JOB_ID }, { status: 202, statusText: 'Accepted' });
        });

        it('starts an export of flow nodes on the flow it belongs to', () => {
            const body = { agent_node_list: [3], edge_list: [] } as unknown as PartialExportRequest;

            observe(service.startFlowNodesExport(12, body));

            const start = httpMock.expectOne('/api/graphs/12/partial-export-jobs/');
            expect(start.request.method).toBe('POST');
            expect(start.request.body).toEqual(body);
            start.flush({ job_id: JOB_ID }, { status: 202, statusText: 'Accepted' });
        });

        it('uploads an agent archive with only its file name in the query, even when given flow settings', () => {
            const archive = new File(['PK'], 'agents.zip');

            const outcome = observe(
                service.startImport('agentDefinitions', archive, {
                    preserveUuids: true,
                    replaceExisting: true,
                    importLabels: false,
                })
            );

            const request = httpMock.expectOne(
                (candidate) => candidate.url === '/api/agent-definitions/import-jobs/' && candidate.method === 'POST'
            );
            expect(request.request.body).toBe(archive);
            expect(receivedQuery(request)).toEqual({ file_name: 'agents.zip' });
            request.flush({ job_id: JOB_ID }, { status: 202, statusText: 'Accepted' });
            expect(outcome.values).toEqual([{ id: JOB_ID, kind: 'import', orgId: 7 }]);
        });

        it.each([
            ['keeps reserved characters', 'a+b & c=d?#%.zip', 'a+b & c=d?#%.zip'],
            ['keeps a name of exactly 255 characters', 'x'.repeat(255), 'x'.repeat(255)],
        ])('sends the file name the server keeps: %s', (_case, name, expected) => {
            service.startImport('collections', new File(['PK'], name)).subscribe();

            const request = httpMock.expectOne((candidate) => candidate.url === '/api/source-collections/import-jobs/');
            expect(receivedQuery(request)['file_name']).toBe(expected);
            request.flush({ job_id: JOB_ID }, { status: 202, statusText: 'Accepted' });
        });

        it('sends no file name for a file without one', () => {
            service.startImport('collections', new File(['PK'], '')).subscribe();

            const request = httpMock.expectOne((candidate) => candidate.url === '/api/source-collections/import-jobs/');
            expect(receivedQuery(request)).toEqual({});
            request.flush({ job_id: JOB_ID }, { status: 202, statusText: 'Accepted' });
        });
    });

    describe('with the API on another origin', () => {
        let clickedLinks: HTMLAnchorElement[];

        beforeEach(() => {
            setUp('https://api.example.com/api/');
            clickedLinks = [];
            vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) {
                clickedLinks.push(this);
            });
        });

        afterEach(() => document.querySelectorAll('iframe').forEach((frame) => frame.remove()));

        it('downloads in a hidden frame, so an error answer cannot replace the app', () => {
            service.downloadExport(STARTED_EXPORT, 'Orders.zip').subscribe();

            httpMock
                .expectOne(`https://api.example.com/api/transfer-jobs/${JOB_ID}/download-ticket/`)
                .flush({ download_url: `/api/transfer-jobs/${JOB_ID}/download/?ticket=t-1` });

            const frame = document.querySelector('iframe');
            expect(clickedLinks).toEqual([]);
            expect(frame?.hidden).toBe(true);
            expect(frame?.src).toBe(`https://api.example.com/api/transfer-jobs/${JOB_ID}/download/?ticket=t-1`);

            vi.advanceTimersByTime(DOWNLOAD_FRAME_LIFETIME_MS);
            expect(document.querySelector('iframe')).toBeNull();
        });
    });
});
