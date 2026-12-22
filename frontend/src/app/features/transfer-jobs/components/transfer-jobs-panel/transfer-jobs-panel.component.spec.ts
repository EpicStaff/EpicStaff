import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting, TestRequest } from '@angular/common/http/testing';
import { signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';

import { isUnfinishedTransferJob, TransferJob } from '../../../../core/models/transfer-job.model';
import { ActiveOrgService } from '../../../../services/auth/active-org.service';
import { ProfileService } from '../../../../services/auth/profile.service';
import { ConfigService } from '../../../../services/config';
import { TransferJobsPanelComponent } from './transfer-jobs-panel.component';

const LIST_URL = '/api/transfer-jobs/';

function job(overrides: Partial<TransferJob>): TransferJob {
    return {
        id: 'job-1',
        kind: 'export',
        main_entity: 'Flow',
        status: 'completed',
        display_name: 'Orders',
        file_name: 'Orders.zip',
        result: { excluded: [] },
        error: null,
        created_at: '2026-11-06T10:00:00Z',
        finished_at: '2026-11-06T10:01:00Z',
        expires_at: '2026-11-13T10:01:00Z',
        ...overrides,
    } as TransferJob;
}

const READY_EXPORT = job({ id: 'ready', display_name: 'Orders' });
const RUNNING_EXPORT = job({
    id: 'running',
    status: 'running',
    display_name: '3 tools',
    main_entity: 'PythonCodeTool',
    file_name: null,
    result: null,
    finished_at: null,
    expires_at: null,
});
const FAILED_IMPORT = job({
    id: 'failed',
    kind: 'import',
    status: 'failed',
    display_name: 'handbook.zip',
    main_entity: 'SourceCollection',
    result: null,
    error: { code: 'import_failed', message: 'The archive is damaged.' },
});

// jsdom has no ResizeObserver; the buttons' collapse-on-overflow directive only needs it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

describe('TransferJobsPanelComponent', () => {
    let fixture: ComponentFixture<TransferJobsPanelComponent>;
    let element: HTMLElement;
    let httpMock: HttpTestingController;

    beforeEach(() => {
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        TestBed.configureTestingModule({
            imports: [TransferJobsPanelComponent],
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: '/api/' } },
                { provide: ProfileService, useValue: { currentUserSignal: signal({ id: 1 }) } },
                { provide: ActiveOrgService, useValue: { activeOrgId: signal(7) } },
            ],
        });
        httpMock = TestBed.inject(HttpTestingController);
        fixture = TestBed.createComponent(TransferJobsPanelComponent);
        element = fixture.nativeElement as HTMLElement;
        fixture.detectChanges();
        TestBed.tick();
    });

    afterEach(() => {
        httpMock.verify();
        vi.restoreAllMocks();
        vi.unstubAllGlobals();
    });

    function pendingListRequests(): TestRequest[] {
        return httpMock
            .match((request) => request.url === LIST_URL && request.method === 'GET')
            .filter((request) => !request.cancelled);
    }

    /**
     * Answers every pending request for the list as a server holding `jobs`, newest first, would: the slice the
     * request's limit and offset ask for (50 from the start by default), of the jobs its status filter keeps. Taken
     * out of the testing controller, a request read beforehand is passed in to be answered.
     */
    function answerFromServer(jobs: TransferJob[], requests: TestRequest[] = pendingListRequests()): void {
        for (const request of requests) {
            const params = request.request.params;
            const matching = params.has('status') ? jobs.filter(isUnfinishedTransferJob) : jobs;
            const offset = Number(params.get('offset') ?? 0);
            const limit = Number(params.get('limit') ?? 50);
            request.flush({ count: matching.length, results: matching.slice(offset, offset + limit) });
        }
        fixture.detectChanges();
    }

    /** The panel and the store both ask for the list when it opens; the last request is the one that counts. */
    function answerList(...jobs: TransferJob[]): void {
        answerFromServer(jobs);
    }

    /** Finished exports named "Job 1" (the newest) to "Job <count>". */
    function finishedJobs(count: number): TransferJob[] {
        return Array.from({ length: count }, (_, index) =>
            job({ id: `job-${index + 1}`, display_name: `Job ${index + 1}` })
        );
    }

    function names(): string[] {
        return rows().map((listed) => listed.querySelector('.transfer-jobs-panel__name')?.textContent?.trim() ?? '');
    }

    function namesOf(jobs: TransferJob[]): string[] {
        return jobs.map((listed) => listed.display_name ?? '');
    }

    function moreButton(): HTMLButtonElement | null {
        return element.querySelector<HTMLButtonElement>('[data-test="transfer-jobs-more"] button');
    }

    function rows(): HTMLElement[] {
        return Array.from(element.querySelectorAll<HTMLElement>('[data-test="transfer-job"]'));
    }

    function row(name: string): HTMLElement {
        const found = rows().find((candidate) => candidate.textContent?.includes(name));
        if (!found) throw new Error(`No row for ${name}`);
        return found;
    }

    function button(within: HTMLElement, label: string): HTMLButtonElement | null {
        return within.querySelector<HTMLButtonElement>(`button[aria-label="${label}"]`);
    }

    function deleteRequest(id: string): TestRequest {
        return httpMock.expectOne(
            (request) => request.url === `/api/transfer-jobs/${id}/` && request.method === 'DELETE'
        );
    }

    function pageParams(request: TestRequest): [string | null, string | null] {
        return [request.request.params.get('limit'), request.request.params.get('offset')];
    }

    it('pages from the right offset after a job of a later page is cleared', () => {
        let server = finishedJobs(25);
        answerFromServer(server);
        expect(names()).toEqual(namesOf(server.slice(0, 10)));

        moreButton()!.click();
        let requests = pendingListRequests();
        expect(requests.map(pageParams)).toEqual([['10', '10']]);
        answerFromServer(server, requests);

        button(row('Job 15'), 'Clear Job 15')!.click();
        deleteRequest('job-15').flush(null, { status: 204, statusText: 'No Content' });
        server = server.filter((listed) => listed.id !== 'job-15');
        fixture.detectChanges();

        moreButton()!.click();
        requests = pendingListRequests();
        expect(requests.map(pageParams)).toEqual([['10', '19']]);
        answerFromServer(server, requests);

        expect(names()).toEqual(namesOf(server));
    });

    it('lists each job once when a new job pushed the older ones down meanwhile', () => {
        answerFromServer(finishedJobs(12));
        const withNewJob = [job({ id: 'new', display_name: 'New job' }), ...finishedJobs(12)];

        moreButton()!.click();
        // The page at offset 10 now starts with Job 10, which is listed already.
        answerFromServer(withNewJob);
        expect(names()).toEqual(namesOf(finishedJobs(12)));

        // The list is loaded again, which brings the new job in at its top.
        answerFromServer(withNewJob);
        expect(names()).toEqual(namesOf(withNewJob));
        expect(moreButton()).toBeNull();
    });

    it('downloads the archive of the export the user picked, under its file name', () => {
        const linkClick = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => undefined);
        answerList(READY_EXPORT);

        button(row('Orders'), 'Download Orders')!.click();
        httpMock
            .expectOne('/api/transfer-jobs/ready/download-ticket/')
            .flush({ download_url: '/api/transfer-jobs/ready/download/?ticket=t-1' });

        const links = linkClick.mock.contexts as HTMLAnchorElement[];
        expect(links.map((link) => [link.href, link.download])).toEqual([
            [new URL('/api/transfer-jobs/ready/download/?ticket=t-1', document.baseURI).href, 'Orders.zip'],
        ]);
    });

    it('clears all only after the user confirms, and lists the running jobs the server kept', () => {
        answerList(RUNNING_EXPORT, READY_EXPORT, FAILED_IMPORT);
        const clearAllButton = element.querySelector<HTMLButtonElement>(
            '[data-test="transfer-jobs-clear-all"] button'
        )!;
        const dialogButton = (selector: string) =>
            document.querySelector<HTMLButtonElement>(`.dialog-container ${selector} button`)!;

        clearAllButton.click();
        fixture.detectChanges();
        dialogButton('.cancel-button').click();
        fixture.detectChanges();
        httpMock.expectNone((request) => request.method === 'POST');
        expect(names()).toEqual(['3 tools', 'Orders', 'handbook.zip']);

        clearAllButton.click();
        fixture.detectChanges();
        dialogButton('.confirm-button').click();
        fixture.detectChanges();
        httpMock
            .expectOne((request) => request.url === '/api/transfer-jobs/clear/' && request.method === 'POST')
            .flush({ deleted: 2 });
        answerList(RUNNING_EXPORT);

        expect(names()).toEqual(['3 tools']);
    });
});
