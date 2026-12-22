import { HttpErrorResponse, provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting, TestRequest } from '@angular/common/http/testing';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { By } from '@angular/platform-browser';
import { provideRouter, Router } from '@angular/router';
import { ConfirmationDialogData, ConfirmationDialogService, SelectComponent } from '@shared/components';
import { GetOrganizationResponse } from '@shared/models';
import { Observable, of, Subject, throwError } from 'rxjs';
import type { Mock } from 'vitest';

import { ApiGetRequest } from '../../../../core/models/api-request.model';
import { ConfigService } from '../../../../services/config';
import { ToastService } from '../../../../services/notifications';
import { AdminOrganizationsService } from '../../../role-base-access/services/admin/organizations.service';
import { PluginAdminActivityComponent } from '../../components/plugin-admin-activity/plugin-admin-activity.component';
import {
    PluginReviewDialogData,
    PluginReviewDialogResult,
} from '../../components/plugin-review-dialog/plugin-review-dialog.component';
import { PluginActivityEvent, PluginAdminActivityQuery } from '../../models/plugin-activity.model';
import { PluginDetail } from '../../models/plugin-admin.model';
import { PluginActivityApiService } from '../../services/plugin-activity-api.service';
import { PluginDialogsService } from '../../services/plugin-dialogs.service';
import { PluginStoreApiService } from '../../services/plugin-store-api.service';
import { PluginsAdminStorageService } from '../../services/plugins-admin-storage.service';
import { buildErrorBody } from '../../testing/plugin-error-fixtures';
import {
    buildFailedMigrationUpgrade,
    buildMigratingUpgrade,
    buildPluginActivityEvent,
    buildPluginDetail,
    buildPluginMarketDeprecation,
    buildPluginMarketRevocation,
    buildPluginMarketSourceRef,
    buildPluginMarketUpdate,
    buildPluginPurgeProgress,
    buildPluginUpgrade,
    buildUpgradePackageReview,
} from '../../testing/plugin-fixtures';
import { PLUGIN_DETAIL_POLL_MS, PluginAdminDetailPageComponent } from './plugin-admin-detail-page.component';

class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

const UNINSTALLED = buildPluginDetail({
    state: 'uninstalling',
    allowed_actions: ['reinstall', 'purge'],
    uninstall_requested_at: '2026-10-21T09:00:00Z',
    purge_after: '2026-11-20T09:00:00Z',
});
const PREPARING = buildPluginDetail({
    current_version: '0.6.0',
    allowed_actions: ['cancel_upgrade', 'purge'],
    open_upgrade: buildPluginUpgrade(),
    upgrade: { to_version: '0.7.0', stage: 'preparing', failed: false },
});
const OFFLINE = buildPluginDetail({
    state: 'maintenance',
    current_version: '0.6.0',
    allowed_actions: ['purge'],
    open_upgrade: buildMigratingUpgrade(),
    upgrade: { to_version: '0.7.0', stage: 'migrating', failed: false },
});
const FAILED = buildPluginDetail({
    state: 'maintenance',
    current_version: '0.7.0',
    allowed_actions: ['retry_upgrade', 'restore_backup', 'purge'],
    open_upgrade: buildFailedMigrationUpgrade(),
    upgrade: { to_version: '0.7.1', stage: 'migrating', failed: true },
    needs_attention: true,
});
const DELETING = buildPluginDetail({
    state: 'purging',
    allowed_actions: [],
    uninstall_requested_at: '2026-10-21T09:00:00Z',
    purge_after: '2026-10-21T09:00:00Z',
    purge_started_at: '2026-10-21T09:00:00Z',
    purge_progress: buildPluginPurgeProgress(),
});

function notFound(): HttpErrorResponse {
    return new HttpErrorResponse({
        status: 404,
        error: {
            type: 'client_error',
            errors: [{ code: 'plugin_not_found', detail: 'Not found.', attr: null, context: null }],
        },
    });
}

function organization(id: number, name: string): GetOrganizationResponse {
    return { id, name } as GetOrganizationResponse;
}

describe('PluginAdminDetailPageComponent', () => {
    let fixture: ComponentFixture<PluginAdminDetailPageComponent>;
    let element: HTMLElement;
    let storage: {
        getPlugin: Mock<(identifier: string) => Observable<PluginDetail>>;
        reinstallPlugin: Mock<(identifier: string) => Observable<PluginDetail>>;
        cancelUpgrade: Mock<(identifier: string) => Observable<PluginDetail>>;
        retryUpgrade: Mock<(identifier: string) => Observable<PluginDetail>>;
        retryRemoval: Mock<(identifier: string) => Observable<PluginDetail>>;
        forgetPlugin: Mock<(identifier: string) => void>;
    };
    let confirm: Mock<(options: ConfirmationDialogData) => Observable<boolean | 'close'>>;
    let navigateByUrl: Mock;

    function render(plugin: PluginDetail): void {
        storage.getPlugin.mockReturnValue(of(plugin));
        fixture = TestBed.createComponent(PluginAdminDetailPageComponent);
        element = fixture.nativeElement as HTMLElement;
        fixture.componentRef.setInput('identifier', plugin.identifier);
        refresh();
    }

    function refresh(): void {
        fixture.detectChanges();
        TestBed.tick();
        fixture.detectChanges();
    }

    function poll(): void {
        vi.advanceTimersByTime(PLUGIN_DETAIL_POLL_MS);
        refresh();
    }

    function text(node: Element | null | undefined): string {
        return node?.textContent?.replace(/\s+/g, ' ').trim() ?? '';
    }

    function headerButtons(): string[] {
        return Array.from(element.querySelectorAll('.detail__actions button')).map((button) => text(button));
    }

    function headerButton(label: string): HTMLButtonElement {
        return Array.from(element.querySelectorAll<HTMLButtonElement>('.detail__actions button')).find(
            (button) => text(button) === label
        )!;
    }

    beforeEach(() => {
        vi.useFakeTimers();
        vi.setSystemTime(new Date('2026-10-21T12:00:00Z'));
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        storage = {
            getPlugin: vi.fn(),
            reinstallPlugin: vi.fn(() => of(buildPluginDetail({ state: 'provisioning' }))),
            cancelUpgrade: vi.fn(() => of(buildPluginDetail({ state: 'provisioning' }))),
            retryUpgrade: vi.fn(() => of(PREPARING)),
            retryRemoval: vi.fn(() => of(DELETING)),
            forgetPlugin: vi.fn(),
        };
        confirm = vi.fn(() => of<boolean | 'close'>(true));
        TestBed.configureTestingModule({
            imports: [PluginAdminDetailPageComponent],
            providers: [
                provideRouter([]),
                { provide: PluginsAdminStorageService, useValue: storage },
                { provide: PluginDialogsService, useValue: {} },
                { provide: PluginStoreApiService, useValue: {} },
                { provide: ConfirmationDialogService, useValue: { confirm } },
                { provide: ToastService, useValue: { success: vi.fn(), warning: vi.fn(), error: vi.fn() } },
            ],
        });
        navigateByUrl = vi.spyOn(TestBed.inject(Router), 'navigateByUrl').mockResolvedValue(true) as unknown as Mock;
    });

    afterEach(() => {
        vi.useRealTimers();
        vi.unstubAllGlobals();
    });

    it('offers exactly the actions the server allows, leaving out ones this page does not know', () => {
        render(
            buildPluginDetail({
                allowed_actions: ['transfer', 'uninstall', 'purge'],
            } as unknown as Partial<PluginDetail>)
        );
        expect(headerButtons()).toEqual(['Uninstall…', 'Delete permanently…']);
        fixture.destroy();

        render(UNINSTALLED);
        expect(headerButtons()).toEqual(['Reinstall', 'Delete permanently…']);
        fixture.destroy();

        render(buildPluginDetail({ state: 'uploaded', allowed_actions: [] }));
        expect(element.querySelector('.detail__actions')).toBeNull();
    });

    it('reinstalls only after confirmation', () => {
        render(UNINSTALLED);
        storage.getPlugin.mockReturnValue(of(buildPluginDetail({ state: 'provisioning' })));

        confirm.mockReturnValueOnce(of(false));
        headerButton('Reinstall').click();
        expect(storage.reinstallPlugin).not.toHaveBeenCalled();

        headerButton('Reinstall').click();
        refresh();

        expect(storage.reinstallPlugin).toHaveBeenCalledExactlyOnceWith('weather');
    });

    it('cancels the upgrade only after confirmation', () => {
        render(PREPARING);

        confirm.mockReturnValueOnce(of(false));
        headerButton('Cancel upgrade').click();
        expect(storage.cancelUpgrade).not.toHaveBeenCalled();

        headerButton('Cancel upgrade').click();
        refresh();

        expect(storage.cancelUpgrade).toHaveBeenCalledExactlyOnceWith('weather');
    });

    it.each([
        ['Retry removal', { ...DELETING, allowed_actions: ['retry_removal'] } as PluginDetail, 'retryRemoval' as const],
        ['Retry', FAILED, 'retryUpgrade' as const],
    ])('sends %s at once, without asking for confirmation', (label, plugin, request) => {
        render(plugin);

        headerButton(label).click();
        refresh();

        expect(confirm).not.toHaveBeenCalled();
        expect(storage[request]).toHaveBeenCalledExactlyOnceWith('weather');
    });

    it('asks again every few seconds while the plugin is being deleted, then forgets it and leaves once it is gone', () => {
        render(DELETING);
        expect(storage.getPlugin).toHaveBeenCalledTimes(1);

        poll();
        expect(storage.getPlugin).toHaveBeenCalledTimes(2);

        storage.getPlugin.mockReturnValue(throwError(() => notFound()));
        poll();

        expect(storage.forgetPlugin).toHaveBeenCalledWith('weather');
        expect(navigateByUrl).toHaveBeenCalledWith('/workspace/plugins');

        poll();
        expect(storage.getPlugin).toHaveBeenCalledTimes(3);
    });

    it('keeps the plugin shown and keeps asking after a failed poll', () => {
        render(DELETING);
        storage.getPlugin.mockReturnValue(throwError(() => new HttpErrorResponse({ status: 502, error: null })));
        poll();

        expect(element.querySelector('app-fetch-error-state')).toBeNull();
        expect(navigateByUrl).not.toHaveBeenCalled();

        storage.getPlugin.mockReturnValue(of(DELETING));
        poll();
        expect(storage.getPlugin).toHaveBeenCalledTimes(3);
    });

    it('never polls a plugin with nothing under way', () => {
        render(UNINSTALLED);
        poll();
        poll();

        expect(storage.getPlugin).toHaveBeenCalledTimes(1);
    });

    it('does not leave the page for a plugin it cannot find on first load', () => {
        storage.getPlugin.mockReturnValue(throwError(() => notFound()));
        fixture = TestBed.createComponent(PluginAdminDetailPageComponent);
        element = fixture.nativeElement as HTMLElement;
        fixture.componentRef.setInput('identifier', 'weather');
        refresh();

        expect(element.querySelector('app-fetch-error-state')).not.toBeNull();
        expect(navigateByUrl).not.toHaveBeenCalled();
        expect(storage.forgetPlugin).not.toHaveBeenCalled();
    });

    it('polls while an upgrade is open and stops once it is done', () => {
        render(PREPARING);
        storage.getPlugin.mockReturnValue(of(OFFLINE));
        poll();

        storage.getPlugin.mockReturnValue(of(buildPluginDetail({ current_version: '0.7.0' })));
        poll();
        poll();

        expect(storage.getPlugin).toHaveBeenCalledTimes(3);
    });

    it('polls after an upgrade while organizations are still upgrading, until none is', () => {
        render(buildPluginDetail({ current_version: '0.7.0', upgrade_hooks: { upgrading: 1, upgrade_failed: 1 } }));

        storage.getPlugin.mockReturnValue(
            of(buildPluginDetail({ current_version: '0.7.0', upgrade_hooks: { upgrading: 0, upgrade_failed: 1 } }))
        );
        poll();
        poll();

        expect(storage.getPlugin).toHaveBeenCalledTimes(2);
    });
});

describe('PluginAdminDetailPageComponent activity', () => {
    it("asks for the plugin's activity in every organization, then in the organization picked", () => {
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        const listPluginActivity: Mock<
            (identifier: string, query: PluginAdminActivityQuery) => Observable<ApiGetRequest<PluginActivityEvent>>
        > = vi.fn(() => of({ count: 1, next: null, previous: null, results: [buildPluginActivityEvent()] }));
        const plugin = buildPluginDetail();
        TestBed.configureTestingModule({
            imports: [PluginAdminDetailPageComponent],
            providers: [
                provideRouter([]),
                { provide: PluginsAdminStorageService, useValue: { getPlugin: () => of(plugin) } },
                { provide: PluginDialogsService, useValue: {} },
                { provide: PluginStoreApiService, useValue: {} },
                { provide: PluginActivityApiService, useValue: { listPluginActivity } },
                {
                    provide: AdminOrganizationsService,
                    useValue: {
                        list: () =>
                            of({
                                count: 2,
                                next: null,
                                previous: null,
                                results: [organization(4, 'Bravo'), organization(3, 'Acme')],
                            }),
                    },
                },
            ],
        });
        const fixture = TestBed.createComponent(PluginAdminDetailPageComponent);
        fixture.componentRef.setInput('identifier', plugin.identifier);
        const refresh = (): void => {
            fixture.detectChanges();
            TestBed.tick();
            fixture.detectChanges();
        };
        refresh();

        Array.from((fixture.nativeElement as HTMLElement).querySelectorAll('.detail__tabs app-tab-button'))
            .find((tab) => tab.textContent?.trim() === 'Activity')!
            .querySelector('button')!
            .click();
        refresh();

        expect(listPluginActivity).toHaveBeenCalledWith('weather', { page: 1, pageSize: 50, organizationId: null });

        const filter = fixture.debugElement
            .query(By.directive(PluginAdminActivityComponent))
            .query(By.directive(SelectComponent)).componentInstance as SelectComponent;
        filter.changed.emit(3);
        refresh();

        expect(listPluginActivity).toHaveBeenLastCalledWith('weather', { page: 1, pageSize: 50, organizationId: 3 });
        vi.unstubAllGlobals();
    });
});

/** The review dialog: records what it was opened with. */
class FakePluginDialogs {
    readonly opened: PluginReviewDialogData[] = [];

    openReview(data: PluginReviewDialogData): Subject<PluginReviewDialogResult | undefined> {
        this.opened.push(data);
        return new Subject<PluginReviewDialogResult | undefined>();
    }
}

describe('PluginAdminDetailPageComponent plugin from a market source', () => {
    const INSTALL_URL = '/api/admin/plugin-store/install/';
    /** Weather 0.1.0 from the Beacon market, which offers 0.2.0. */
    const UPDATABLE = buildPluginDetail({
        market_source: buildPluginMarketSourceRef({ id: 9, name: 'Beacon market', url: 'https://beacon.example/' }),
        market_update: buildPluginMarketUpdate(),
    });

    let fixture: ComponentFixture<PluginAdminDetailPageComponent>;
    let element: HTMLElement;
    let http: HttpTestingController;
    let dialogs: FakePluginDialogs;
    let getPlugin: Mock<(identifier: string) => Observable<PluginDetail>>;

    function render(plugin: PluginDetail): void {
        getPlugin.mockReturnValue(of(plugin));
        fixture = TestBed.createComponent(PluginAdminDetailPageComponent);
        element = fixture.nativeElement as HTMLElement;
        fixture.componentRef.setInput('identifier', plugin.identifier);
        refresh();
    }

    function refresh(): void {
        fixture.detectChanges();
        TestBed.tick();
        fixture.detectChanges();
    }

    function text(node: Element | null | undefined): string {
        return node?.textContent?.replace(/\s+/g, ' ').trim() ?? '';
    }

    function clickReviewUpdate(): void {
        element.querySelector<HTMLButtonElement>('.update app-button button')!.click();
        refresh();
    }

    function expectInstall(): TestRequest {
        return http.expectOne((request) => request.method === 'POST' && request.url === INSTALL_URL);
    }

    beforeEach(() => {
        vi.useFakeTimers();
        vi.setSystemTime(new Date('2026-11-19T10:00:00Z'));
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        getPlugin = vi.fn();
        dialogs = new FakePluginDialogs();
        TestBed.configureTestingModule({
            imports: [PluginAdminDetailPageComponent],
            providers: [
                provideRouter([]),
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: '/api/' } },
                { provide: PluginsAdminStorageService, useValue: { getPlugin } },
                { provide: PluginDialogsService, useValue: dialogs },
                { provide: ConfirmationDialogService, useValue: { confirm: vi.fn() } },
                { provide: ToastService, useValue: { success: vi.fn(), warning: vi.fn(), error: vi.fn() } },
            ],
        });
        http = TestBed.inject(HttpTestingController);
    });

    // No test may leave a request unanswered or send one it did not expect.
    afterEach(() => {
        vi.useRealTimers();
        vi.unstubAllGlobals();
        http.verify();
    });

    it("shows the market's deprecation message as text, never as markup", () => {
        render(
            buildPluginDetail({
                market_source: buildPluginMarketSourceRef(),
                market_deprecation: buildPluginMarketDeprecation({ message: '<b>Use Weather Pro</b>' }),
            })
        );

        const notice = element.querySelector('app-plugin-deprecation-notice');
        expect(text(notice)).toContain('<b>Use Weather Pro</b>');
        expect(notice?.querySelector('b')).toBeNull();
    });

    it("shows the revoking market's name and reason as text, never as markup", () => {
        render(
            buildPluginDetail({
                ...UPDATABLE,
                market_revocation: buildPluginMarketRevocation({
                    market_name: '<b>Beacon</b>',
                    reason: '<img src=x onerror=alert(1)>',
                }),
            })
        );

        const warning = element.querySelector('app-plugin-revocation-banner .revocation')!;
        expect(text(warning)).toContain('Revoked by <b>Beacon</b>');
        expect(text(warning)).toContain('<img src=x onerror=alert(1)>');
        expect(warning.querySelector('img, b')).toBeNull();
    });

    it('downloads the offered version from the bound source once, then opens its upgrade review', () => {
        render(UPDATABLE);

        clickReviewUpdate();
        const install = expectInstall();
        expect(install.request.body).toEqual({ source_id: 9, plugin_identifier: 'weather', version: '0.2.0' });

        // A second click while it downloads sends nothing.
        clickReviewUpdate();

        const review = buildUpgradePackageReview({ version: '0.2.0', current_version: '0.1.0' });
        install.flush(review);
        refresh();
        expect(dialogs.opened).toEqual([{ review }]);
    });

    it("says why a download was refused, in the server's words, and shows the plugin as it is now", () => {
        render(UPDATABLE);
        clickReviewUpdate();
        const loads = getPlugin.mock.calls.length;
        const message =
            "Beacon market's index expired on 2026-11-18; sync again once the market publishes a fresh one.";

        expectInstall().flush(buildErrorBody('market_index_expired', message), { status: 409, statusText: 'Conflict' });
        refresh();

        expect(dialogs.opened).toEqual([]);
        expect(text(element.querySelector('.update__error[role="alert"]'))).toBe(message);
        expect(getPlugin).toHaveBeenCalledTimes(loads + 1);
    });
});
