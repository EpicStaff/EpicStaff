import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting, TestRequest } from '@angular/common/http/testing';
import { signal, WritableSignal } from '@angular/core';
import { TestBed } from '@angular/core/testing';

import { ActiveOrgService } from '../../services/auth/active-org.service';
import { ProfileService } from '../../services/auth/profile.service';
import { SessionEndService } from '../../services/auth/session-end.service';
import { ConfigService } from '../../services/config';
import { ToastMessage, ToastService } from '../../services/notifications';
import { ExportTransferJob, isUnfinishedTransferJob, TransferJob } from '../models/transfer-job.model';
import { TransferJobsService } from './transfer-jobs.service';
import { TRANSFER_JOBS_LIST_POLL_INTERVAL_MS, TransferJobsStoreService } from './transfer-jobs-store.service';

const LIST_URL = '/api/transfer-jobs/';

function job(overrides: Partial<TransferJob> = {}): TransferJob {
    return {
        id: 'job-1',
        kind: 'export',
        main_entity: 'Flow',
        status: 'running',
        display_name: 'Orders',
        file_name: null,
        result: null,
        error: null,
        created_at: '2026-11-06T10:00:00Z',
        finished_at: null,
        expires_at: null,
        ...overrides,
    } as TransferJob;
}

function page(...jobs: TransferJob[]): { count: number; results: TransferJob[] } {
    return { count: jobs.length, results: jobs };
}

describe('TransferJobsStoreService', () => {
    let store: TransferJobsStoreService;
    let httpMock: HttpTestingController;
    let user: WritableSignal<{ id: number } | null>;
    let orgId: WritableSignal<number | null>;
    let toasts: ToastMessage[];

    beforeEach(() => {
        vi.useFakeTimers();
        user = signal({ id: 1 });
        orgId = signal(7);
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: '/api/' } },
                { provide: ProfileService, useValue: { currentUserSignal: user } },
                { provide: ActiveOrgService, useValue: { activeOrgId: orgId } },
            ],
        });
        httpMock = TestBed.inject(HttpTestingController);
        TestBed.inject(ToastService).toasts$.subscribe((current) => (toasts = current));
        store = TestBed.inject(TransferJobsStoreService);
        TestBed.tick();
    });

    afterEach(() => {
        httpMock.verify();
        vi.useRealTimers();
        vi.restoreAllMocks();
    });

    function expectFullList(): TestRequest {
        return httpMock.expectOne((request) => request.url === LIST_URL && !request.params.has('status'));
    }

    function expectUnfinishedCheck(): TestRequest {
        return httpMock.expectOne(
            (request) => request.url === LIST_URL && request.params.getAll('status')?.join() === 'queued,running'
        );
    }

    /** Answers a load of the list: the first page with these jobs, and the unfinished ones among them. */
    function answerLoad(...jobs: TransferJob[]): void {
        expectFullList().flush(page(...jobs));
        expectUnfinishedCheck().flush(page(...jobs.filter(isUnfinishedTransferJob)));
    }

    function expectNoListRequest(): void {
        httpMock.expectNone((request) => request.url === LIST_URL);
    }

    function nextCheck(): void {
        vi.advanceTimersByTime(TRANSFER_JOBS_LIST_POLL_INTERVAL_MS);
    }

    const COMPLETED_EXPORT = job({ status: 'completed', file_name: 'Orders.zip', result: { excluded: [] } });

    it('follows a job left unfinished before the page was loaded and offers its archive once ready', () => {
        answerLoad(job({ status: 'running' }));
        expect(store.unfinishedCount()).toBe(1);

        nextCheck();
        expectUnfinishedCheck().flush(page());
        answerLoad(COMPLETED_EXPORT);

        expect(store.unfinishedCount()).toBe(0);
        expect(store.jobs().map((listed) => listed.status)).toEqual(['completed']);
        const ready = toasts.find((toast) => toast.action !== null);
        expect(ready?.message).toContain('Orders');
        // Offered, not downloaded on its own.
        httpMock.expectNone('/api/transfer-jobs/job-1/download-ticket/');

        ready?.action?.run();
        httpMock.expectOne('/api/transfer-jobs/job-1/download-ticket/');
    });

    it('loads the jobs of the organization the user switched to', () => {
        answerLoad(job({ id: 'job-in-7', status: 'running' }));

        orgId.set(9);
        TestBed.tick();

        expect(store.jobs()).toEqual([]);
        answerLoad(job({ id: 'job-in-9', status: 'completed' }));
        expect(store.jobs().map((listed) => listed.id)).toEqual(['job-in-9']);
        // The job of the organization left behind is no longer checked.
        nextCheck();
        expectNoListRequest();
    });

    it('stops and forgets the jobs on sign-out', () => {
        answerLoad(job({ status: 'running' }));

        TestBed.inject(SessionEndService).notifyEnded();

        expect(store.jobs()).toEqual([]);
        expect(store.unfinishedCount()).toBe(0);
        nextCheck();
        nextCheck();
        expectNoListRequest();
    });

    it('deletes a finished job on the server and removes it from the list, but sends nothing for a running one', () => {
        const finished = job({ status: 'completed' });
        const running = job({ id: 'job-2', status: 'running' });
        answerLoad(finished, running);

        store.clearJob(running);
        httpMock.expectNone('/api/transfer-jobs/job-2/');

        store.clearJob(finished);
        const request = httpMock.expectOne('/api/transfer-jobs/job-1/');
        expect(request.request.method).toBe('DELETE');
        request.flush(null, { status: 204, statusText: 'No Content' });

        expect(store.jobs().map((listed) => listed.id)).toEqual(['job-2']);
    });

    it('asks the server once to clear, then shows the jobs it kept and how many are still unfinished', () => {
        const running = job({ id: 'job-2', status: 'running' });
        answerLoad(COMPLETED_EXPORT, running, job({ id: 'job-3', status: 'queued' }));

        store.clearAll();
        store.clearAll();
        httpMock
            .expectOne((request) => request.url === '/api/transfer-jobs/clear/' && request.method === 'POST')
            .flush({ deleted: 2 });
        answerLoad(running);

        expect(store.jobs().map((listed) => listed.id)).toEqual(['job-2']);
        expect(store.unfinishedCount()).toBe(1);
        expect(store.isClearingAll()).toBe(false);
    });
    it('updates a job that moved from queued to running without loading the whole list', () => {
        answerLoad(job({ status: 'queued' }));

        nextCheck();
        expectUnfinishedCheck().flush(page(job({ status: 'running' })));

        expect(store.jobs().map((listed) => listed.status)).toEqual(['running']);
        httpMock.expectNone((request) => request.url === LIST_URL && !request.params.has('status'));
        nextCheck();
        expectUnfinishedCheck();
    });

    it('counts and follows an unfinished job older than the jobs the first page holds', () => {
        expectFullList().flush({ count: 51, results: [COMPLETED_EXPORT] });
        expectUnfinishedCheck().flush(page(job({ id: 'old-job', status: 'running' })));

        expect(store.totalCount()).toBe(51);
        expect(store.unfinishedCount()).toBe(1);
        nextCheck();
        expectUnfinishedCheck();
    });

    it('stops checking once the last unfinished job has ended', () => {
        answerLoad(job({ status: 'running' }));
        nextCheck();
        expectUnfinishedCheck().flush(page());
        answerLoad(job({ status: 'completed' }));

        nextCheck();
        nextCheck();

        expectNoListRequest();
    });

    describe('downloading an export', () => {
        const TICKET_URL = '/api/transfer-jobs/job-1/download-ticket/';

        function errorToasts(): string[] {
            return toasts.filter((toast) => toast.type === 'error').map((toast) => toast.message);
        }

        it.each([
            {
                case: 'a 404 says it is not available without saying why',
                status: 404,
                detail: 'Not found.',
                shown: 'This export is no longer available to you.',
            },
            {
                case: "a 410 shows the server's reason",
                status: 410,
                detail: 'The archive was removed.',
                shown: 'The archive was removed.',
            },
        ])('loads the list again when the download is refused: $case', ({ status, detail, shown }) => {
            answerLoad(COMPLETED_EXPORT);

            store.download(COMPLETED_EXPORT as ExportTransferJob);
            httpMock
                .expectOne(TICKET_URL)
                .flush(
                    { type: 'client_error', errors: [{ code: 'unknown', detail: detail, attr: null, context: null }] },
                    { status, statusText: 'Refused' }
                );

            expect(errorToasts()).toEqual([shown]);
            answerLoad();
            expect(store.jobs()).toEqual([]);
        });

        it('loads the list again when a download started elsewhere finds the export no longer available', () => {
            answerLoad(COMPLETED_EXPORT);

            TestBed.inject(TransferJobsService)
                .downloadExport({ id: 'job-1', kind: 'export', orgId: 7 }, 'Orders.zip')
                .subscribe({ error: () => undefined });
            httpMock.expectOne(TICKET_URL).flush(
                {
                    type: 'client_error',
                    errors: [{ code: 'unknown', detail: 'Not found.', attr: null, context: null }],
                },
                { status: 404, statusText: 'Not Found' }
            );

            answerLoad();
            expect(store.jobs()).toEqual([]);
        });
    });

    describe('paging', () => {
        function finishedJobs(count: number): TransferJob[] {
            return Array.from({ length: count }, (_, index) =>
                job({ id: `job-${index + 1}`, status: 'completed', file_name: 'a.zip', result: { excluded: [] } })
            );
        }

        function expectPage(offset: number): TestRequest {
            return httpMock.expectOne(
                (request) =>
                    request.url === LIST_URL &&
                    request.params.get('offset') === String(offset) &&
                    request.params.get('limit') === '10'
            );
        }

        function ids(): string[] {
            return store.jobs().map((listed) => listed.id);
        }

        it('loads again every job the user has paged to, so a refresh keeps them listed', () => {
            const server = finishedJobs(25);
            expectFullList().flush({ count: 25, results: server.slice(0, 10) });
            expectUnfinishedCheck().flush(page());
            store.loadMore();
            expectPage(10).flush({ count: 25, results: server.slice(10, 20) });

            store.reload();
            const refresh = expectFullList();
            expect([refresh.request.params.get('limit'), refresh.request.params.get('offset')]).toEqual(['20', null]);
            refresh.flush({ count: 25, results: server.slice(0, 20) });
            expectUnfinishedCheck().flush(page());

            expect(ids()).toEqual(server.slice(0, 20).map((listed) => listed.id));
            expect(store.remainingCount()).toBe(5);
        });

        it('keeps a page that came while the list was loading again', () => {
            const server = finishedJobs(25);
            expectFullList().flush({ count: 25, results: server.slice(0, 10) });
            expectUnfinishedCheck().flush(page());

            store.reload();
            const refresh = expectFullList();
            const check = expectUnfinishedCheck();
            store.loadMore();
            expectPage(10).flush({ count: 25, results: server.slice(10, 20) });
            refresh.flush({ count: 25, results: server.slice(0, 10) });
            check.flush(page());

            expect(ids()).toEqual(server.slice(0, 20).map((listed) => listed.id));
        });

        it('drops a listed job the server no longer has once every job fits the refreshed list', () => {
            const server = finishedJobs(12);
            expectFullList().flush({ count: 12, results: server.slice(0, 10) });
            expectUnfinishedCheck().flush(page());
            store.loadMore();
            expectPage(10).flush({ count: 12, results: server.slice(10) });

            // Another tab cleared the oldest job.
            store.reload();
            expectFullList().flush(page(...server.slice(0, 11)));
            expectUnfinishedCheck().flush(page());

            expect(ids()).toEqual(server.slice(0, 11).map((listed) => listed.id));
        });

        it('asks for nothing more once every job is listed', () => {
            answerLoad(...finishedJobs(10));

            store.loadMore();

            expectNoListRequest();
            expect(store.remainingCount()).toBe(0);
        });

        it('drops a page still loading when the organization changes', () => {
            expectFullList().flush({ count: 25, results: finishedJobs(10) });
            expectUnfinishedCheck().flush(page());
            store.loadMore();
            const stale = expectPage(10);

            orgId.set(9);
            TestBed.tick();

            expect(stale.cancelled).toBe(true);
            expect(store.isLoadingMore()).toBe(false);
            answerLoad();
        });
    });

    it('keeps a job that started running meanwhile when clearing it is refused, and loads the list again', () => {
        const queued = job({ status: 'queued' });
        answerLoad(queued);

        store.clearJob(queued);
        httpMock.expectOne('/api/transfer-jobs/job-1/').flush(
            {
                type: 'client_error',
                errors: [{ code: 'job_running', detail: 'The job is running.', attr: null, context: null }],
            },
            { status: 409, statusText: 'Conflict' }
        );

        expect(store.jobs()).toHaveLength(1);
        expectFullList();
        expectUnfinishedCheck();
    });

    it('removes a job the server no longer has when clearing it', () => {
        const finished = job({ status: 'completed' });
        answerLoad(finished);

        store.clearJob(finished);
        httpMock.expectOne('/api/transfer-jobs/job-1/').flush(null, { status: 404, statusText: 'Not Found' });

        expect(store.jobs()).toEqual([]);
    });

    it('loads the list again when clearing all fails, as some jobs may be gone', () => {
        answerLoad(COMPLETED_EXPORT);

        store.clearAll();
        httpMock
            .expectOne((request) => request.url === '/api/transfer-jobs/clear/' && request.method === 'POST')
            .flush(
                {
                    type: 'server_error',
                    errors: [{ code: 'unknown', detail: 'The server is busy.', attr: null, context: null }],
                },
                { status: 500, statusText: 'Server Error' }
            );

        expect(store.isClearingAll()).toBe(false);
        answerLoad();
        expect(store.jobs()).toEqual([]);
    });

    it.each([
        { case: 'no jobs at all', listed: [], total: 0, expected: false },
        { case: 'only running jobs, all listed', listed: [job({ id: 'job-2' })], total: 1, expected: false },
        { case: 'a queued job', listed: [job({ id: 'job-2' }), job({ status: 'queued' })], total: 2, expected: true },
        { case: 'a failed job', listed: [job({ status: 'failed' })], total: 1, expected: true },
        {
            case: 'running jobs listed and more not listed yet',
            listed: [job({ id: 'job-2' })],
            total: 11,
            expected: true,
        },
    ])('has something to clear with $case: $expected', ({ listed, total, expected }) => {
        expectFullList().flush({ count: total, results: listed });
        expectUnfinishedCheck().flush(page(...listed.filter(isUnfinishedTransferJob)));

        expect(store.hasClearableJobs()).toBe(expected);
    });
});
