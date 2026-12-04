import { HttpErrorResponse } from '@angular/common/http';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { ConfirmationDialogData, ConfirmationDialogService } from '@shared/components';
import { Observable, of, Subject, throwError } from 'rxjs';
import type { Mock } from 'vitest';

import { ApiGetRequest } from '../../../../core/models/api-request.model';
import { ToastService } from '../../../../services/notifications';
import { PluginGrant, PluginOrgRemovedJob, PluginState } from '../../models/plugin-admin.model';
import { PluginSuspendPreview } from '../../models/plugin-suspend-preview.model';
import { PluginDialogsService } from '../../services/plugin-dialogs.service';
import { PluginsAdminStorageService } from '../../services/plugins-admin-storage.service';
import {
    buildOrgRemovedJob,
    buildPluginGrant,
    buildSuspendPreview,
    buildUpgradeHook,
} from '../../testing/plugin-fixtures';
import { PluginGrantPurgeTarget } from '../plugin-purge-dialog/plugin-purge-dialog.component';
import { PluginSuspendDialogData } from '../plugin-suspend-dialog/plugin-suspend-dialog.component';
import { PLUGIN_GRANTS_POLL_MS, PluginGrantsTableComponent } from './plugin-grants-table.component';

class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

function page(grants: PluginGrant[]): ApiGetRequest<PluginGrant> {
    return { count: grants.length, next: null, previous: null, results: grants };
}

const ACTIVE = buildPluginGrant();
const INSTALLING = buildPluginGrant({
    id: 6,
    organization: { id: 4, name: 'Bravo' },
    state: 'granting',
    allowed_actions: ['suspend'],
    owned_resource_count: 0,
    install_hook: { state: 'running', attempt: 1, started_at: '2026-10-21T08:00:05Z', finished_at: null, error: null },
});
const FAILED = buildPluginGrant({
    id: 7,
    organization: { id: 5, name: 'Charlie' },
    state: 'install_failed',
    allowed_actions: ['retry_install', 'suspend'],
    owned_resource_count: 1,
    last_hook_error: 'The plugin node reported no result in time',
    install_hook: {
        state: 'failed',
        attempt: 1,
        started_at: '2026-10-21T08:00:05Z',
        finished_at: '2026-10-21T08:00:35Z',
        error: 'EpicStaff answered 403: permission_denied',
    },
});
const FRONTEND_ONLY = buildPluginGrant({
    id: 8,
    organization: { id: 6, name: 'Delta' },
    service_account: null,
    install_hook: null,
    owned_resource_count: 0,
});
const SUSPENDED = buildPluginGrant({
    id: 9,
    organization: { id: 7, name: 'Echo' },
    state: 'suspended',
    allowed_actions: ['resume'],
    suspended_at: '2026-10-21T09:00:00Z',
    purge_after: '2026-11-20T09:00:00Z',
});

/** Acme's data being deleted: Weather's hook waits for its next try after a failed first attempt. */
const DELETING = buildPluginGrant({
    state: 'purging',
    allowed_actions: [],
    purge_started_at: '2026-10-21T09:00:00Z',
    org_removed_hook: buildOrgRemovedJob({ error: 'Weather answered 500: database is locked' }),
});

/** Foxtrot's upgrade hook failed once; it is tried again by itself in a minute. */
const UPGRADING = buildPluginGrant({
    id: 10,
    organization: { id: 8, name: 'Foxtrot' },
    state: 'upgrading',
    allowed_actions: ['suspend', 'purge'],
    installed_version: '0.6.0',
    upgrade_hook: buildUpgradeHook(),
});
/** Golf's upgrade hook ran out of automatic retries. */
const UPGRADE_FAILED = buildPluginGrant({
    id: 11,
    organization: { id: 9, name: 'Golf' },
    state: 'upgrade_failed',
    allowed_actions: ['retry_upgrade', 'suspend', 'purge'],
    installed_version: '0.6.0',
    last_hook_error: 'The upgrade hook did not answer in time',
    upgrade_hook: buildUpgradeHook({
        state: 'failed',
        attempt: 3,
        next_attempt_at: null,
        finished_at: '2026-10-21T10:11:00Z',
        error: 'Weather answered HTTP 500.',
    }),
});

/** The grant as the server answers once its install runs again. */
function installing(grant: PluginGrant): PluginGrant {
    return {
        ...grant,
        state: 'granting',
        allowed_actions: ['suspend'],
        install_hook: grant.install_hook ? { ...grant.install_hook, state: 'pending' } : null,
    };
}

describe('PluginGrantsTableComponent', () => {
    let fixture: ComponentFixture<PluginGrantsTableComponent>;
    let element: HTMLElement;
    let storage: {
        listGrants: Mock<
            (identifier: string, page: number, pageSize: number) => Observable<ApiGetRequest<PluginGrant>>
        >;
        retryHook: Mock<(identifier: string, grantId: number) => Observable<PluginGrant>>;
        resumeGrant: Mock<(identifier: string, grantId: number) => Observable<PluginGrant>>;
        retryOrgRemovedJob: Mock<(identifier: string, jobId: number) => Observable<PluginOrgRemovedJob>>;
        getSuspendPreview: (identifier: string, grantId: number) => Observable<PluginSuspendPreview>;
        suspendGrant: (identifier: string, grantId: number) => Observable<PluginGrant>;
    };
    let openSuspend: Mock<(data: PluginSuspendDialogData<PluginGrant>) => Observable<PluginGrant | undefined>>;
    let openGrantPurge: Mock<(data: PluginGrantPurgeTarget) => Observable<PluginGrant | undefined>>;
    let confirm: Mock<(options: ConfirmationDialogData) => Observable<boolean | 'close'>>;
    let toast: { success: Mock; warning: Mock; error: Mock };
    let changes: number;

    function render(): void {
        fixture = TestBed.createComponent(PluginGrantsTableComponent);
        element = fixture.nativeElement as HTMLElement;
        fixture.componentRef.setInput('identifier', 'weather');
        fixture.componentRef.setInput('pluginName', 'Weather');
        fixture.componentRef.setInput('canGrant', true);
        fixture.componentInstance.grantsChanged.subscribe(() => changes++);
        refresh();
    }

    function refresh(): void {
        fixture.detectChanges();
        TestBed.tick();
        fixture.detectChanges();
    }

    function poll(): void {
        vi.advanceTimersByTime(PLUGIN_GRANTS_POLL_MS);
        refresh();
    }

    function rowOf(organization: string): HTMLElement {
        return Array.from(element.querySelectorAll<HTMLElement>('.table-row')).find((row) =>
            row.textContent?.includes(organization)
        )!;
    }

    function actionButton(organization: string, label: string): HTMLButtonElement | undefined {
        return Array.from(rowOf(organization).querySelectorAll<HTMLButtonElement>('button')).find(
            (button) => button.textContent?.trim() === label
        );
    }

    function retryButton(organization: string): HTMLButtonElement | undefined {
        return actionButton(organization, 'Retry install');
    }

    /** The labels of the row's buttons, in order. */
    function actionLabels(organization: string): string[] {
        return Array.from(rowOf(organization).querySelectorAll<HTMLButtonElement>('.grants__actions button')).map(
            (button) => button.textContent?.trim() ?? ''
        );
    }

    beforeEach(() => {
        vi.useFakeTimers();
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        changes = 0;
        storage = {
            listGrants: vi.fn(() => of(page([ACTIVE]))),
            retryHook: vi.fn(() => of(installing(FAILED))),
            resumeGrant: vi.fn(() => of({ ...SUSPENDED, state: 'active' as const, allowed_actions: ['suspend'] })),
            retryOrgRemovedJob: vi.fn(() =>
                of(buildOrgRemovedJob({ next_attempt_at: null, allowed_actions: ['skip'] }))
            ),
            // Answers only for the grant asked about, so a request for another grant fails.
            getSuspendPreview: (identifier, grantId) =>
                identifier === 'weather' && grantId === ACTIVE.id
                    ? of(buildSuspendPreview({ grant: { id: grantId, state: 'active' } }))
                    : throwError(() => new Error(`no preview for ${identifier}/${grantId}`)),
            suspendGrant: (identifier, grantId) =>
                identifier === 'weather' && grantId === ACTIVE.id
                    ? of({ ...ACTIVE, state: 'suspended' as const })
                    : throwError(() => new Error(`no grant ${identifier}/${grantId}`)),
        };
        openSuspend = vi.fn(() => of<PluginGrant | undefined>(undefined));
        openGrantPurge = vi.fn(() => of<PluginGrant | undefined>(undefined));
        confirm = vi.fn(() => of<boolean | 'close'>(true));
        toast = { success: vi.fn(), warning: vi.fn(), error: vi.fn() };
        TestBed.configureTestingModule({
            imports: [PluginGrantsTableComponent],
            providers: [
                { provide: PluginsAdminStorageService, useValue: storage },
                { provide: PluginDialogsService, useValue: { openSuspend, openGrantPurge } },
                { provide: ConfirmationDialogService, useValue: { confirm } },
                { provide: ToastService, useValue: toast },
            ],
        });
    });

    afterEach(() => {
        vi.useRealTimers();
        vi.unstubAllGlobals();
    });

    it("shows exactly the actions the grant allows, in the server's order, whatever its state", () => {
        storage.listGrants.mockReturnValue(
            of(
                page([
                    ACTIVE,
                    FAILED,
                    SUSPENDED,
                    // The buttons never come from the state: an active grant the server allows nothing on has none.
                    { ...FRONTEND_ONLY, allowed_actions: [] },
                    buildPluginGrant({ id: 10, organization: { id: 8, name: 'Foxtrot' }, allowed_actions: ['resume'] }),
                ])
            )
        );
        render();

        expect(actionLabels('Acme')).toEqual(['Suspend…', 'Delete data…']);
        expect(actionLabels('Charlie')).toEqual(['Retry install', 'Suspend…']);
        expect(actionLabels('Echo')).toEqual(['Resume']);
        expect(actionLabels('Delta')).toEqual([]);
        expect(actionLabels('Foxtrot')).toEqual(['Resume']);
    });

    it('retries a failed install only after confirmation, then no longer offers it', () => {
        storage.listGrants.mockReturnValue(of(page([FAILED])));
        render();
        // What the server says once the retry is accepted.
        storage.listGrants.mockReturnValue(of(page([installing(FAILED)])));

        confirm.mockReturnValueOnce(of(false));
        retryButton('Charlie')!.click();
        expect(storage.retryHook).not.toHaveBeenCalled();

        retryButton('Charlie')!.click();
        refresh();

        expect(confirm).toHaveBeenCalledTimes(2);
        expect(storage.retryHook).toHaveBeenCalledWith('weather', FAILED.id);
        expect(retryButton('Charlie')).toBeUndefined();
    });

    it('resumes only after a confirmation that escapes the names, then tells the page and reloads', () => {
        storage.listGrants.mockReturnValue(of(page([{ ...SUSPENDED, organization: { id: 7, name: '<b>Echo</b>' } }])));
        render();
        storage.listGrants.mockReturnValue(of(page([{ ...SUSPENDED, state: 'active', allowed_actions: ['suspend'] }])));

        confirm.mockReturnValueOnce(of(false));
        actionButton('Echo', 'Resume')!.click();
        expect(storage.resumeGrant).not.toHaveBeenCalled();

        actionButton('Echo', 'Resume')!.click();
        refresh();

        expect(confirm.mock.calls[1][0].message).toContain('&lt;b&gt;Echo&lt;/b&gt;');
        expect(storage.resumeGrant).toHaveBeenCalledWith('weather', SUSPENDED.id);
        expect(changes).toBe(1);
        expect(storage.listGrants).toHaveBeenCalledTimes(2);
        expect(rowOf('Echo').textContent).toContain('Active');
        expect(actionLabels('Echo')).toEqual(['Suspend…']);
    });

    it('leaves out an action this page does not know', () => {
        const unknownAction = { ...ACTIVE, allowed_actions: ['transfer', 'suspend'] } as unknown as PluginGrant;
        storage.listGrants.mockReturnValue(of(page([unknownAction])));
        render();

        expect(actionLabels('Acme')).toEqual(['Suspend…']);
    });

    it('polls its page while a grant installs, stops once none does, and tells the page the state moved', () => {
        storage.listGrants.mockReturnValue(of(page([INSTALLING])));
        render();
        expect(storage.listGrants).toHaveBeenCalledTimes(1);

        poll();
        poll();
        expect(storage.listGrants).toHaveBeenCalledTimes(3);
        expect(storage.listGrants).toHaveBeenLastCalledWith('weather', 1, 20);
        expect(changes).toBe(0);

        storage.listGrants.mockReturnValue(of(page([{ ...INSTALLING, state: 'active' }])));
        poll();
        expect(storage.listGrants).toHaveBeenCalledTimes(4);
        expect(rowOf('Bravo').textContent).toContain('Active');
        expect(changes).toBe(1);

        poll();
        poll();
        expect(storage.listGrants).toHaveBeenCalledTimes(4);
    });

    it('drops a poll still on its way when a retry reloads the page, so the failure never comes back', () => {
        const stalePoll = new Subject<ApiGetRequest<PluginGrant>>();
        storage.listGrants
            .mockReturnValueOnce(of(page([INSTALLING, FAILED])))
            .mockReturnValueOnce(stalePoll)
            .mockReturnValue(of(page([INSTALLING, installing(FAILED)])));
        render();
        // The poll asks and waits for its answer.
        poll();
        expect(storage.listGrants).toHaveBeenCalledTimes(2);

        retryButton('Charlie')!.click();
        refresh();
        expect(storage.listGrants).toHaveBeenCalledTimes(3);

        // The poll's answer was read before the retry: it still says the install failed.
        stalePoll.next(page([INSTALLING, FAILED]));
        stalePoll.complete();
        refresh();

        expect(retryButton('Charlie')).toBeUndefined();
    });

    it('keeps polling after a failed poll', () => {
        storage.listGrants
            .mockReturnValueOnce(of(page([INSTALLING])))
            .mockReturnValueOnce(throwError(() => new HttpErrorResponse({ status: 502, error: null })))
            .mockReturnValue(of(page([{ ...INSTALLING, state: 'active' }])));
        render();

        poll();
        poll();

        expect(storage.listGrants).toHaveBeenCalledTimes(3);
        expect(rowOf('Bravo').textContent).toContain('Active');
    });

    it('skips the polls while the browser tab is hidden', () => {
        let hidden = false;
        const hiddenProperty = vi.spyOn(document, 'hidden', 'get').mockImplementation(() => hidden);
        try {
            storage.listGrants.mockReturnValue(of(page([INSTALLING])));
            render();
            hidden = true;
            poll();
            poll();
            expect(storage.listGrants).toHaveBeenCalledTimes(1);

            hidden = false;
            poll();
            expect(storage.listGrants).toHaveBeenCalledTimes(2);
        } finally {
            hiddenProperty.mockRestore();
        }
    });

    it('never polls when no grant installs', () => {
        storage.listGrants.mockReturnValue(of(page([ACTIVE, FAILED])));
        render();

        poll();
        poll();

        expect(storage.listGrants).toHaveBeenCalledTimes(1);
    });

    it('stops polling when destroyed', () => {
        storage.listGrants.mockReturnValue(of(page([INSTALLING])));
        render();
        poll();
        expect(storage.listGrants).toHaveBeenCalledTimes(2);

        fixture.destroy();
        vi.advanceTimersByTime(PLUGIN_GRANTS_POLL_MS * 3);

        expect(storage.listGrants).toHaveBeenCalledTimes(2);
    });

    it('keeps polling after an action while a grant still installs', () => {
        storage.listGrants.mockReturnValue(of(page([SUSPENDED, INSTALLING])));
        render();
        storage.listGrants.mockReturnValue(
            of(page([{ ...SUSPENDED, state: 'active', allowed_actions: ['suspend'] }, INSTALLING]))
        );

        actionButton('Echo', 'Resume')!.click();
        refresh();
        expect(storage.listGrants).toHaveBeenCalledTimes(2);

        poll();
        expect(storage.listGrants).toHaveBeenCalledTimes(3);
    });

    it('polls while a row deletes its data, and tells the page once the row is gone', () => {
        storage.listGrants.mockReturnValue(
            of(page([ACTIVE, { ...DELETING, id: 6, organization: { id: 4, name: 'Bravo' } }]))
        );
        render();

        poll();
        expect(storage.listGrants).toHaveBeenCalledTimes(2);
        expect(changes).toBe(0);

        storage.listGrants.mockReturnValue(of(page([ACTIVE])));
        poll();
        expect(storage.listGrants).toHaveBeenCalledTimes(3);
        expect(changes).toBe(1);

        poll();
        expect(storage.listGrants).toHaveBeenCalledTimes(3);
    });

    it('retries a failed upgrade only after confirmation', () => {
        storage.listGrants.mockReturnValue(of(page([UPGRADE_FAILED])));
        storage.retryHook.mockReturnValue(
            of({ ...UPGRADE_FAILED, state: 'upgrading', allowed_actions: ['suspend', 'purge'] })
        );
        render();
        storage.listGrants.mockReturnValue(of(page([UPGRADING])));

        confirm.mockReturnValueOnce(of(false));
        actionButton('Golf', 'Retry upgrade')!.click();
        expect(storage.retryHook).not.toHaveBeenCalled();

        actionButton('Golf', 'Retry upgrade')!.click();
        refresh();

        expect(storage.retryHook).toHaveBeenCalledWith('weather', UPGRADE_FAILED.id);
        expect(changes).toBe(0);
    });

    it('polls while an organization is upgrading, and stops once none is', () => {
        storage.listGrants.mockReturnValue(of(page([UPGRADING])));
        render();

        storage.listGrants.mockReturnValue(of(page([{ ...UPGRADING, state: 'active', installed_version: '0.7.0' }])));
        poll();
        poll();

        expect(storage.listGrants).toHaveBeenCalledTimes(2);
        expect(changes).toBe(1);
    });

    it('suspends only through the suspend preview, then tells the page and reloads', () => {
        const suspended: PluginGrant = {
            ...ACTIVE,
            state: 'suspended',
            allowed_actions: ['resume'],
            suspended_at: '2026-10-21T09:00:00Z',
            purge_after: '2026-11-20T09:00:00Z',
        };
        openSuspend.mockReturnValue(of(suspended));
        storage.listGrants.mockReturnValue(of(page([ACTIVE])));
        render();
        storage.listGrants.mockReturnValue(of(page([suspended])));

        actionButton('Acme', 'Suspend…')!.click();
        refresh();

        const data = openSuspend.mock.calls[0][0];
        expect([data.kind, data.pluginName, data.organizationName]).toEqual(['suspend', 'Weather', 'Acme']);
        // The dialog asks the admin endpoints about the grant of the row clicked.
        let preview: PluginSuspendPreview | undefined;
        let answer: PluginGrant | undefined;
        data.loadPreview().subscribe((value) => (preview = value));
        data.suspend().subscribe((value) => (answer = value));
        expect(preview?.grant.id).toBe(ACTIVE.id);
        expect(answer).toEqual({ ...ACTIVE, state: 'suspended' });
        expect(changes).toBe(1);
        expect(storage.listGrants).toHaveBeenCalledTimes(2);
        expect(actionLabels('Acme')).toEqual(['Resume']);
    });

    it('reloads after the suspend preview is cancelled, without telling the page anything changed', () => {
        storage.listGrants.mockReturnValue(of(page([ACTIVE])));
        render();

        actionButton('Acme', 'Suspend…')!.click();
        refresh();

        expect(changes).toBe(0);
        expect(storage.listGrants).toHaveBeenCalledTimes(2);
    });

    it('deletes data only through the data deletion preview, then tells the page and reloads', () => {
        openGrantPurge.mockReturnValue(of(DELETING));
        storage.listGrants.mockReturnValue(of(page([ACTIVE])));
        render();
        storage.listGrants.mockReturnValue(of(page([DELETING])));

        actionButton('Acme', 'Delete data…')!.click();
        refresh();

        expect(openGrantPurge).toHaveBeenCalledWith({ identifier: 'weather', pluginName: 'Weather', grant: ACTIVE });
        expect(changes).toBe(1);
        expect(storage.listGrants).toHaveBeenCalledTimes(2);
        expect(actionLabels('Acme')).toEqual([]);
    });

    it('reloads after the data deletion preview is cancelled, without telling the page anything changed', () => {
        storage.listGrants.mockReturnValue(of(page([ACTIVE])));
        render();

        actionButton('Acme', 'Delete data…')!.click();
        refresh();

        expect(changes).toBe(0);
        expect(storage.listGrants).toHaveBeenCalledTimes(2);
    });

    it('warns instead of confirming when a resumed grant comes back with its install failed', () => {
        const resumedFailed: PluginGrant = {
            ...SUSPENDED,
            state: 'install_failed',
            allowed_actions: ['retry_install', 'suspend'],
            suspended_at: null,
            purge_after: null,
        };
        storage.listGrants.mockReturnValue(of(page([SUSPENDED])));
        storage.resumeGrant.mockReturnValue(of(resumedFailed));
        render();
        storage.listGrants.mockReturnValue(of(page([resumedFailed])));

        actionButton('Echo', 'Resume')!.click();
        refresh();

        expect(toast.warning).toHaveBeenCalledTimes(1);
        expect(toast.success).not.toHaveBeenCalled();
        expect(actionLabels('Echo')).toEqual(['Retry install', 'Suspend…']);
    });

    it("keeps a row's buttons waiting while its request is under way", () => {
        const answer = new Subject<PluginGrant>();
        storage.listGrants.mockReturnValue(of(page([SUSPENDED, ACTIVE])));
        storage.resumeGrant.mockReturnValue(answer);
        render();

        actionButton('Echo', 'Resume')!.click();
        refresh();
        expect(actionButton('Echo', 'Resume')!.disabled).toBe(true);
        expect(actionButton('Acme', 'Suspend…')!.disabled).toBe(false);

        const resumed: PluginGrant = { ...SUSPENDED, state: 'active', allowed_actions: ['suspend'] };
        storage.listGrants.mockReturnValue(of(page([resumed, ACTIVE])));
        answer.next(resumed);
        answer.complete();
        refresh();
        expect(actionButton('Echo', 'Suspend…')!.disabled).toBe(false);
    });

    it("loads the grants again when the plugin's state changes, since what each grant allows depends on it", () => {
        storage.listGrants.mockReturnValue(of(page([ACTIVE])));
        render();
        fixture.componentRef.setInput('pluginState', 'running' satisfies PluginState);
        refresh();
        const loads = storage.listGrants.mock.calls.length;

        storage.listGrants.mockReturnValue(of(page([{ ...ACTIVE, allowed_actions: ['purge'] }])));
        fixture.componentRef.setInput('pluginState', 'uninstalling' satisfies PluginState);
        refresh();

        expect(storage.listGrants).toHaveBeenCalledTimes(loads + 1);
        expect(actionLabels('Acme')).toEqual(['Delete data…']);
    });
});
