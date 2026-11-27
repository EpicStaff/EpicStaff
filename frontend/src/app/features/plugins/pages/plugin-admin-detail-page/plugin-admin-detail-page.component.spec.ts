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
import { PluginDevelopmentPanelComponent } from '../../components/plugin-development-panel/plugin-development-panel.component';
import { PluginPurgeTarget } from '../../components/plugin-purge-dialog/plugin-purge-dialog.component';
import {
    PluginReviewDialogData,
    PluginReviewDialogResult,
} from '../../components/plugin-review-dialog/plugin-review-dialog.component';
import { PluginUninstallDialogData } from '../../components/plugin-uninstall-dialog/plugin-uninstall-dialog.component';
import { PluginActivityEvent, PluginAdminActivityQuery } from '../../models/plugin-activity.model';
import {
    PluginAutomaticUpdateBlocker,
    PluginDetail,
    PluginLifecycleAction,
    PluginMarketUpdate,
    PluginUpgrade,
} from '../../models/plugin-admin.model';
import { PluginRuntimeResponse } from '../../models/plugin-backend.model';
import { PluginDevelopment, PluginDevelopmentUpdate } from '../../models/plugin-development.model';
import { PluginActivityApiService } from '../../services/plugin-activity-api.service';
import { PluginDialogsService } from '../../services/plugin-dialogs.service';
import { PluginStoreApiService } from '../../services/plugin-store-api.service';
import { PluginsAdminStorageService } from '../../services/plugins-admin-storage.service';
import {
    buildAutomaticUpdateAttempt,
    buildBetaMarketUpdateWithStable,
    buildFailedMigrationUpgrade,
    buildMigratingUpgrade,
    buildPackageReview,
    buildPluginActivityEvent,
    buildPluginBackupList,
    buildPluginDetail,
    buildPluginDevelopment,
    buildPluginDevelopmentTarget,
    buildPluginMarketDeprecation,
    buildPluginMarketRevocation,
    buildPluginMarketSourceRef,
    buildPluginMarketUpdate,
    buildPluginPurgeProgress,
    buildPluginRestore,
    buildPluginRuntime,
    buildPluginRuntimeDatabase,
    buildPluginUpgrade,
    buildRemovedMarketSourceRef,
    buildUpgradePackageReview,
} from '../../testing/plugin-fixtures';
import { PLUGIN_ERROR_MESSAGES } from '../../utils/plugin-error-message.util';
import { PLUGIN_DETAIL_POLL_MS, PluginAdminDetailPageComponent } from './plugin-admin-detail-page.component';

class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

function withBackend(hasBackend: boolean): PluginDetail {
    const review = buildPackageReview({ review_state: 'approved' });
    return buildPluginDetail({
        current_package: { ...review, contents: { ...review.contents, has_backend: hasBackend } },
    });
}

function organization(id: number, name: string): GetOrganizationResponse {
    return { id, name } as GetOrganizationResponse;
}

describe('PluginAdminDetailPageComponent tabs', () => {
    let fixture: ComponentFixture<PluginAdminDetailPageComponent>;
    let listPluginActivity: Mock<
        (identifier: string, query: PluginAdminActivityQuery) => Observable<ApiGetRequest<PluginActivityEvent>>
    >;

    function render(plugin: PluginDetail): void {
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
        fixture = TestBed.createComponent(PluginAdminDetailPageComponent);
        fixture.componentRef.setInput('identifier', plugin.identifier);
        refresh();
    }

    function refresh(): void {
        fixture.detectChanges();
        TestBed.tick();
        fixture.detectChanges();
    }

    function tabs(): HTMLElement[] {
        return Array.from((fixture.nativeElement as HTMLElement).querySelectorAll('.detail__tabs app-tab-button'));
    }

    function tabLabels(): string[] {
        return tabs().map((tab) => tab.textContent?.trim() ?? '');
    }

    function openTab(label: string): void {
        tabs()
            .find((tab) => tab.textContent?.trim() === label)!
            .querySelector('button')!
            .click();
        refresh();
    }

    beforeEach(() => {
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        listPluginActivity = vi.fn(() =>
            of({ count: 1, next: null, previous: null, results: [buildPluginActivityEvent()] })
        );
    });

    afterEach(() => vi.unstubAllGlobals());

    it('offers Settings, Limits and Runtime for a plugin whose current package has a backend', () => {
        render(withBackend(true));

        expect(tabLabels()).toEqual(['Overview', 'Organizations', 'Settings', 'Limits', 'Runtime', 'Activity']);
    });

    it('offers Overview, Organizations and Activity for a plugin without a backend', () => {
        render(withBackend(false));

        expect(tabLabels()).toEqual(['Overview', 'Organizations', 'Activity']);
    });

    it("shows the plugin's activity in every organization, with an organization column and filter", () => {
        render(withBackend(false));

        openTab('Activity');

        expect(listPluginActivity).toHaveBeenCalledWith('weather', { page: 1, pageSize: 50, organizationId: null });
        const element = fixture.nativeElement as HTMLElement;
        expect(element.querySelector('app-plugin-admin-activity .table-header')?.textContent).toContain('Organization');
        expect(element.querySelector('app-plugin-admin-activity .table-body')?.textContent).toContain(
            'Weather (plugin) on behalf of ada@example.com'
        );

        const filter = fixture.debugElement
            .query(By.directive(PluginAdminActivityComponent))
            .query(By.directive(SelectComponent)).componentInstance as SelectComponent;
        expect(filter.items().map((item) => item.name)).toEqual(['All organizations', 'Acme', 'Bravo']);

        filter.changed.emit(3);
        refresh();

        expect(listPluginActivity).toHaveBeenLastCalledWith('weather', { page: 1, pageSize: 50, organizationId: 3 });
    });
});

describe('PluginAdminDetailPageComponent source of the plugin', () => {
    let element: HTMLElement;

    function render(plugin: PluginDetail): void {
        TestBed.configureTestingModule({
            imports: [PluginAdminDetailPageComponent],
            providers: [
                provideRouter([]),
                { provide: PluginsAdminStorageService, useValue: { getPlugin: () => of(plugin) } },
                { provide: PluginDialogsService, useValue: {} },
                { provide: PluginStoreApiService, useValue: {} },
            ],
        });
        const fixture = TestBed.createComponent(PluginAdminDetailPageComponent);
        fixture.componentRef.setInput('identifier', plugin.identifier);
        fixture.detectChanges();
        TestBed.tick();
        fixture.detectChanges();
        element = fixture.nativeElement as HTMLElement;
    }

    function sourceLine(): string | null {
        const line = element.querySelector('.detail__header .detail__source');
        return line ? (line.textContent?.replace(/\s+/g, ' ').trim() ?? '') : null;
    }

    function headerText(): string {
        return element.querySelector('.detail__header')?.textContent?.replace(/\s+/g, ' ').trim() ?? '';
    }

    beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));

    afterEach(() => vi.unstubAllGlobals());

    it('names the market source the plugin was installed from, linking to the sources', () => {
        render(buildPluginDetail({ market_source: buildPluginMarketSourceRef() }));

        expect(sourceLine()).toBe('Installed from Acme market');
        expect(element.querySelector('.detail__source a')!.getAttribute('href')).toBe(
            '/workspace/plugin-market/sources'
        );
    });

    it('keeps the address of a removed source, without a link', () => {
        render(buildPluginDetail({ market_source: buildRemovedMarketSourceRef() }));

        expect(sourceLine()).toBe('Installed from https://market.acme.example/ · Source removed: updates unavailable');
        expect(element.querySelector('.detail__source a')).toBeNull();
    });

    it('names no source for an uploaded plugin', () => {
        render(buildPluginDetail({ market_source: null }));

        expect(sourceLine()).toBeNull();
    });

    it('says when the market no longer lists the plugin, and that its updates still arrive', () => {
        render(buildPluginDetail({ market_source: buildPluginMarketSourceRef(), market_listed: false }));

        expect(headerText()).toContain('No longer listed in Acme market; updates still arrive from it');
    });

    it.each([
        ['still listed', buildPluginMarketSourceRef(), true],
        ['whose listing is not known', buildPluginMarketSourceRef(), null],
        ['from a removed source', buildRemovedMarketSourceRef(), null],
        ['uploaded', null, null],
    ])('says nothing of the listing of a plugin %s', (_case, marketSource, listed) => {
        render(buildPluginDetail({ market_source: marketSource, market_listed: listed }));

        expect(headerText()).not.toContain('No longer listed');
    });

    it('says when the market deprecated the version the plugin runs, with its message as text', () => {
        render(
            buildPluginDetail({
                market_source: buildPluginMarketSourceRef(),
                market_deprecation: buildPluginMarketDeprecation({ message: '<b>Use Weather Pro</b>' }),
            })
        );

        const notice = element.querySelector('app-plugin-deprecation-notice');
        expect(notice?.textContent?.trim()).toBe('Version 0.1.0 is deprecated by Acme market: <b>Use Weather Pro</b>');
        expect(notice?.querySelector('b')).toBeNull();
    });

    it('shows no deprecation while the market has not deprecated the version', () => {
        render(buildPluginDetail({ market_source: buildPluginMarketSourceRef() }));

        expect(element.querySelector('app-plugin-deprecation-notice')).toBeNull();
    });
});

const UNINSTALLED = buildPluginDetail({
    state: 'uninstalling',
    allowed_actions: ['reinstall', 'purge'],
    uninstall_requested_at: '2026-10-21T09:00:00Z',
    purge_after: '2026-11-20T09:00:00Z',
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
        error: { status_code: 404, code: 'plugin_not_found', message: 'Not found.' },
    });
}

describe('PluginAdminDetailPageComponent uninstall, reinstall and deletion', () => {
    let fixture: ComponentFixture<PluginAdminDetailPageComponent>;
    let element: HTMLElement;
    let storage: {
        getPlugin: Mock<(identifier: string) => Observable<PluginDetail>>;
        reinstallPlugin: Mock<(identifier: string) => Observable<PluginDetail>>;
        retryRemoval: Mock<(identifier: string) => Observable<PluginDetail>>;
        forgetPlugin: Mock<(identifier: string) => void>;
    };
    let dialogs: {
        openUninstall: Mock<(data: PluginUninstallDialogData) => Observable<PluginDetail | undefined>>;
        openPluginPurge: Mock<(data: PluginPurgeTarget) => Observable<PluginDetail | undefined>>;
    };
    let confirm: Mock<(options: ConfirmationDialogData) => Observable<boolean | 'close'>>;
    let toast: { success: Mock; warning: Mock; error: Mock };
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

    function banner(): string {
        return text(element.querySelector('app-plugin-lifecycle-banner .banner'));
    }

    beforeEach(() => {
        vi.useFakeTimers();
        vi.setSystemTime(new Date('2026-10-21T12:00:00'));
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        storage = {
            getPlugin: vi.fn(),
            reinstallPlugin: vi.fn(() => of(buildPluginDetail({ state: 'provisioning' }))),
            retryRemoval: vi.fn(() => of(DELETING)),
            forgetPlugin: vi.fn(),
        };
        dialogs = {
            openUninstall: vi.fn(() => of<PluginDetail | undefined>(undefined)),
            openPluginPurge: vi.fn(() => of<PluginDetail | undefined>(undefined)),
        };
        confirm = vi.fn(() => of<boolean | 'close'>(true));
        toast = { success: vi.fn(), warning: vi.fn(), error: vi.fn() };
        TestBed.configureTestingModule({
            imports: [PluginAdminDetailPageComponent],
            providers: [
                provideRouter([]),
                { provide: PluginsAdminStorageService, useValue: storage },
                { provide: PluginDialogsService, useValue: dialogs },
                { provide: PluginStoreApiService, useValue: {} },
                { provide: ConfirmationDialogService, useValue: { confirm } },
                { provide: ToastService, useValue: toast },
            ],
        });
        navigateByUrl = vi.spyOn(TestBed.inject(Router), 'navigateByUrl').mockResolvedValue(true) as unknown as Mock;
    });

    afterEach(() => {
        vi.useRealTimers();
        vi.unstubAllGlobals();
    });

    it("offers exactly the actions the plugin allows, in the server's order", () => {
        render(buildPluginDetail());
        expect(headerButtons()).toEqual(['Uninstall…', 'Delete permanently…']);
        fixture.destroy();

        render(UNINSTALLED);
        expect(headerButtons()).toEqual(['Reinstall', 'Delete permanently…']);
        fixture.destroy();

        render({ ...DELETING, allowed_actions: ['retry_removal'] });
        expect(headerButtons()).toEqual(['Retry removal']);
        fixture.destroy();

        render(buildPluginDetail({ state: 'uploaded', allowed_actions: [] }));
        expect(element.querySelector('.detail__actions')).toBeNull();
    });

    it('leaves out an action this page does not know', () => {
        render(buildPluginDetail({ allowed_actions: ['transfer', 'uninstall'] } as unknown as Partial<PluginDetail>));

        expect(headerButtons()).toEqual(['Uninstall…']);
    });

    it('says since when an uninstalled plugin is uninstalled, and until when its data is kept', () => {
        render(UNINSTALLED);

        expect(text(element.querySelector('.detail__badges'))).toContain('Uninstalled');
        expect(banner()).toBe('Uninstalled on Oct 21, 2026. Its data is kept until Nov 20, 2026 (in 30 days).');
    });

    it('shows no banner for a plugin that is neither uninstalled nor being deleted', () => {
        render(buildPluginDetail());

        expect(element.querySelector('app-plugin-lifecycle-banner .banner')).toBeNull();
    });

    it('shows how far the deletion has come, the node included only for a plugin with a backend', () => {
        render(DELETING);
        expect(text(element.querySelector('.detail__badges'))).toContain('Deleting');
        expect(banner()).toBe(
            'Deleting Weather: 1 organization left · 1 data removal waiting · 0 failed · Plugin node: Waiting'
        );
        fixture.destroy();

        render({
            ...DELETING,
            purge_progress: buildPluginPurgeProgress({
                grants_left: 0,
                data_removals_waiting: 0,
                data_removals_failed: 2,
                node: 'failed',
                node_error: 'conflict: the database belongs to another installation',
            }),
        });
        expect(banner()).toBe(
            'Deleting Weather: 0 organizations left · 0 data removals waiting · 2 failed · Plugin node: Failed: ' +
                'conflict: the database belongs to another installation'
        );
        fixture.destroy();

        render({ ...DELETING, purge_progress: buildPluginPurgeProgress({ grants_left: 2, node: 'not_needed' }) });
        expect(banner()).toBe('Deleting Weather: 2 organizations left · 1 data removal waiting · 0 failed');
    });

    it('asks again every few seconds while the plugin is being deleted, then says it was deleted and leaves', () => {
        render(DELETING);
        expect(storage.getPlugin).toHaveBeenCalledTimes(1);

        storage.getPlugin.mockReturnValue(
            of({ ...DELETING, purge_progress: buildPluginPurgeProgress({ grants_left: 0, node: 'removing' }) })
        );
        poll();
        expect(storage.getPlugin).toHaveBeenCalledTimes(2);
        expect(banner()).toContain('Plugin node: Removing');

        storage.getPlugin.mockReturnValue(throwError(() => notFound()));
        poll();

        expect(toast.success).toHaveBeenCalledWith('Weather was deleted.');
        expect(storage.forgetPlugin).toHaveBeenCalledWith('weather');
        expect(navigateByUrl).toHaveBeenCalledWith('/workspace/plugins');

        poll();
        expect(storage.getPlugin).toHaveBeenCalledTimes(3);
    });

    it('keeps the plugin shown and keeps asking after a failed poll, and says the progress may be old', () => {
        render(DELETING);
        storage.getPlugin.mockReturnValue(throwError(() => new HttpErrorResponse({ status: 502, error: null })));
        poll();

        expect(banner()).toContain('Deleting Weather');
        expect(element.querySelector('app-fetch-error-state')).toBeNull();
        expect(text(element.querySelector('.banner--stale'))).toBe(
            "Couldn't refresh: Couldn't load the plugin. Showing the last known progress."
        );

        storage.getPlugin.mockReturnValue(of(DELETING));
        poll();
        expect(storage.getPlugin).toHaveBeenCalledTimes(3);
        expect(element.querySelector('.banner--stale')).toBeNull();
    });

    it('says a plugin on screen that the server no longer knows was deleted, whatever its state', () => {
        render(buildPluginDetail({ open_upgrade: buildPluginUpgrade() }));
        storage.getPlugin.mockReturnValue(throwError(() => notFound()));

        poll();

        expect(toast.success).toHaveBeenCalledWith('Weather was deleted.');
        expect(navigateByUrl).toHaveBeenCalledWith('/workspace/plugins');
    });

    it('never polls a plugin that is not being deleted', () => {
        render(UNINSTALLED);
        poll();
        poll();

        expect(storage.getPlugin).toHaveBeenCalledTimes(1);
    });

    it('says a plugin it cannot find is not found, unless it was being deleted', () => {
        storage.getPlugin.mockReturnValue(throwError(() => notFound()));
        fixture = TestBed.createComponent(PluginAdminDetailPageComponent);
        element = fixture.nativeElement as HTMLElement;
        fixture.componentRef.setInput('identifier', 'weather');
        refresh();

        expect(element.querySelector('app-fetch-error-state')?.textContent).toContain('Plugin not found');
        expect(navigateByUrl).not.toHaveBeenCalled();
        expect(toast.success).not.toHaveBeenCalled();
    });

    it('opens the uninstall preview, and once uninstalled shows the plugin and says so', () => {
        dialogs.openUninstall.mockReturnValue(of(UNINSTALLED));
        render(buildPluginDetail());
        storage.getPlugin.mockReturnValue(of(UNINSTALLED));

        headerButton('Uninstall…').click();
        refresh();

        expect(dialogs.openUninstall).toHaveBeenCalledWith({ identifier: 'weather', pluginName: 'Weather' });
        expect(toast.success).toHaveBeenCalledWith('Weather is uninstalled.');
        expect(headerButtons()).toEqual(['Reinstall', 'Delete permanently…']);
        expect(banner()).toContain('Its data is kept until Nov 20, 2026');
    });

    it('reinstalls only after confirmation, then shows the plugin as it is now', () => {
        render(UNINSTALLED);
        storage.getPlugin.mockReturnValue(of(buildPluginDetail({ state: 'provisioning' })));

        confirm.mockReturnValueOnce(of(false));
        headerButton('Reinstall').click();
        expect(storage.reinstallPlugin).not.toHaveBeenCalled();

        headerButton('Reinstall').click();
        refresh();

        expect(confirm).toHaveBeenLastCalledWith(
            expect.objectContaining({
                message: 'Reinstall Weather? Organizations it was uninstalled from get it back, with their data.',
                confirmText: 'Reinstall',
            })
        );
        expect(storage.reinstallPlugin).toHaveBeenCalledWith('weather');
        expect(toast.success).toHaveBeenCalledWith('Weather is reinstalled.');
        expect(text(element.querySelector('.detail__badges'))).toContain('Provisioning');
        expect(element.querySelector('app-plugin-lifecycle-banner .banner')).toBeNull();
    });

    it('says why a reinstall was refused, and shows the plugin as it is now', () => {
        storage.reinstallPlugin.mockReturnValue(
            throwError(
                () =>
                    new HttpErrorResponse({
                        status: 409,
                        error: { status_code: 409, code: 'plugin_not_uninstalling', message: 'Refused.' },
                    })
            )
        );
        render(UNINSTALLED);

        headerButton('Reinstall').click();
        refresh();

        expect(toast.error).toHaveBeenCalledWith(PLUGIN_ERROR_MESSAGES.plugin_not_uninstalling);
        expect(storage.getPlugin).toHaveBeenCalledTimes(2);
    });

    it('opens the deletion preview, and once deleting starts polling', () => {
        dialogs.openPluginPurge.mockReturnValue(of(DELETING));
        render(UNINSTALLED);
        storage.getPlugin.mockReturnValue(of(DELETING));

        headerButton('Delete permanently…').click();
        refresh();

        expect(dialogs.openPluginPurge).toHaveBeenCalledWith({ identifier: 'weather', pluginName: 'Weather' });
        expect(toast.success).toHaveBeenCalledWith('Deleting Weather.');
        expect(banner()).toContain('Deleting Weather:');
        const loads = storage.getPlugin.mock.calls.length;

        poll();
        expect(storage.getPlugin).toHaveBeenCalledTimes(loads + 1);
    });

    it('asks the node again to remove the plugin on Retry removal', () => {
        render({ ...DELETING, allowed_actions: ['retry_removal'] });

        headerButton('Retry removal').click();
        refresh();

        expect(confirm).not.toHaveBeenCalled();
        expect(storage.retryRemoval).toHaveBeenCalledWith('weather');
        expect(toast.success).toHaveBeenCalledWith('The plugin node tries again to remove Weather.');
    });
});

describe('PluginAdminDetailPageComponent upgrades', () => {
    let fixture: ComponentFixture<PluginAdminDetailPageComponent>;
    let element: HTMLElement;
    let storage: {
        getPlugin: Mock<(identifier: string) => Observable<PluginDetail>>;
        cancelUpgrade: Mock<(identifier: string) => Observable<PluginDetail>>;
        retryUpgrade: Mock<(identifier: string) => Observable<PluginDetail>>;
        getRuntime: Mock;
        listBackups: Mock;
    };
    let openReview: Mock;
    let confirm: Mock<(options: ConfirmationDialogData) => Observable<boolean | 'close'>>;
    let toast: { success: Mock; warning: Mock; error: Mock };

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

    function withBackendPackage(plugin: PluginDetail): PluginDetail {
        const review = buildPackageReview({ review_state: 'approved' });
        return {
            ...plugin,
            current_package: { ...review, contents: { ...review.contents, has_backend: true, has_database: true } },
        };
    }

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

    function bannerLines(): string[] {
        return Array.from(element.querySelectorAll('app-plugin-lifecycle-banner .banner')).map((line) => text(line));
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
        vi.setSystemTime(new Date('2026-10-21T10:04:00Z'));
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        storage = {
            getPlugin: vi.fn(),
            cancelUpgrade: vi.fn(() => of(buildPluginDetail({ state: 'provisioning' }))),
            retryUpgrade: vi.fn(() => of(PREPARING)),
            getRuntime: vi.fn(() =>
                of(
                    buildPluginRuntime({
                        database: buildPluginRuntimeDatabase(),
                        upgrade: { from_version: '0.7.0', to_version: '0.7.1' },
                    })
                )
            ),
            listBackups: vi.fn(() => of(buildPluginBackupList())),
        };
        openReview = vi.fn(() => of(undefined));
        confirm = vi.fn(() => of<boolean | 'close'>(true));
        toast = { success: vi.fn(), warning: vi.fn(), error: vi.fn() };
        TestBed.configureTestingModule({
            imports: [PluginAdminDetailPageComponent],
            providers: [
                provideRouter([]),
                { provide: PluginsAdminStorageService, useValue: storage },
                { provide: PluginDialogsService, useValue: { openReview } },
                { provide: PluginStoreApiService, useValue: {} },
                { provide: ConfirmationDialogService, useValue: { confirm } },
                { provide: ToastService, useValue: toast },
            ],
        });
        vi.spyOn(TestBed.inject(Router), 'navigateByUrl').mockResolvedValue(true);
    });

    afterEach(() => {
        vi.useRealTimers();
        vi.unstubAllGlobals();
    });

    it('says what is prepared while the plugin keeps running, with the node’s step', () => {
        render(PREPARING);

        expect(bannerLines()).toEqual(['Preparing 0.7.0 — Weather keeps running (Downloading the package)']);
        expect(headerButtons()).toEqual(['Cancel upgrade', 'Delete permanently…']);
    });

    it('says the plugin is offline, with the step and for how long', () => {
        render(OFFLINE);

        expect(bannerLines()).toEqual([
            'Upgrading to 0.7.0 — Weather is offline (Running migrations · offline for 3 min)',
        ]);
        expect(text(element.querySelector('.detail__badges'))).toContain('Maintenance');
    });

    it('keeps the time offline out of what a screen reader hears, as it changes every minute', () => {
        render(OFFLINE);

        const detail = element.querySelector('app-plugin-lifecycle-banner .banner__detail')!;
        const unannounced = Array.from(detail.querySelectorAll('[aria-hidden="true"]')).map((part) => text(part));
        expect(unannounced).toEqual(['· offline for 3 min']);
        expect(detail.closest('[aria-live]')).not.toBeNull();
        const heard = Array.from(detail.childNodes)
            .filter((node) => !(node instanceof Element && node.getAttribute('aria-hidden') === 'true'))
            .map((node) => node.textContent)
            .join('');
        expect(heard).toBe('(Running migrations)');
    });

    it('says an upgrade that adds a backend keeps the plugin running', () => {
        render(
            buildPluginDetail({
                open_upgrade: buildPluginUpgrade({ stage: 'migrating', step: 'migrate', adds_backend: true }),
            })
        );

        expect(bannerLines()).toEqual(['Upgrading to 0.7.0 — Weather keeps running (Running migrations)']);
        expect(element.textContent).toContain('Runtime');
    });

    it('says while doing what an upgrade failed, why, and that the database already holds its changes', () => {
        render(FAILED);

        expect(bannerLines()).toEqual([
            'The upgrade to 0.7.1 failed while running migrations: 005_broken.sql line 1: [22012] division by zero',
            'The database already holds changes of 0.7.1. Restore the backup to go back.',
        ]);
        expect(headerButtons()).toEqual(['Retry', 'Restore backup…', 'Delete permanently…']);
    });

    it('names the stage when the node reported no step, and leaves out the database line when it is unchanged', () => {
        render({
            ...FAILED,
            open_upgrade: buildFailedMigrationUpgrade({ step: null, database_changed: false, last_error: null }),
        });

        expect(bannerLines()).toEqual(['The upgrade to 0.7.1 failed while running migrations: no reason was given']);
    });

    it('shows a restore under way, then the database restored, as the latest news', () => {
        render({ ...FAILED, open_upgrade: buildFailedMigrationUpgrade({ restore: buildPluginRestore() }) });
        expect(bannerLines()).toContain(
            'Restoring the database from the backup taken before the upgrade to 0.7.1 (Restoring the backup)'
        );
        fixture.destroy();

        render({
            ...FAILED,
            allowed_actions: ['cancel_upgrade', 'retry_upgrade', 'restore_backup', 'purge'],
            open_upgrade: buildFailedMigrationUpgrade({
                database_changed: false,
                last_error: 'Database restored from x.dump. Retry, upload a newer version, or cancel the upgrade.',
                restore: buildPluginRestore({ state: 'succeeded', finished_at: '2026-10-21T11:06:00Z' }),
            }),
        });
        expect(bannerLines()).toEqual([
            'The upgrade to 0.7.1 is stopped.',
            'Database restored from the backup taken before the upgrade to 0.7.1',
        ]);
        expect(headerButtons()).toContain('Cancel upgrade');
    });

    it("names a restore's backup by its file name when the server no longer knows why it was taken", () => {
        render({
            ...FAILED,
            open_upgrade: buildFailedMigrationUpgrade({
                restore: buildPluginRestore({ backup: { id: null, file_name: 'x.dump', reason: null } }),
            }),
        });

        expect(bannerLines()).toContain('Restoring the database from the backup x.dump (Restoring the backup)');
    });

    it('says a failed restore, and how to undo it once the database was touched', () => {
        render({
            ...FAILED,
            open_upgrade: buildFailedMigrationUpgrade({
                restore: buildPluginRestore({
                    state: 'failed',
                    step: 'restore',
                    pre_restore_backup_id: 63,
                    last_error: 'pg_restore: error: could not execute query',
                    finished_at: '2026-10-21T11:06:00Z',
                }),
            }),
        });

        expect(bannerLines().at(-1)).toBe(
            'The restore failed while restoring the backup: pg_restore: error: could not execute query. ' +
                'Restore the backup taken before the restore to undo it.'
        );
    });

    it('treats a restore from before the latest failure as history', () => {
        render({
            ...FAILED,
            open_upgrade: buildFailedMigrationUpgrade({
                failed_at: '2026-10-21T11:20:00Z',
                restore: buildPluginRestore({ state: 'succeeded', finished_at: '2026-10-21T11:06:00Z' }),
            }),
        });

        expect(bannerLines()).toHaveLength(2);
        expect(bannerLines()[0]).toContain('failed while running migrations');
    });

    it('counts the organizations still upgrading once the upgrade is done, and polls until none is', () => {
        render(buildPluginDetail({ current_version: '0.7.0', upgrade_hooks: { upgrading: 1, upgrade_failed: 1 } }));
        expect(bannerLines()).toEqual(['Organizations upgrading: 1 · failed: 1']);

        storage.getPlugin.mockReturnValue(
            of(buildPluginDetail({ current_version: '0.7.0', upgrade_hooks: { upgrading: 0, upgrade_failed: 1 } }))
        );
        poll();
        poll();

        expect(storage.getPlugin).toHaveBeenCalledTimes(2);
        expect(bannerLines()).toEqual(['Organizations upgrading: 0 · failed: 1']);
    });

    it('polls while an upgrade is open and stops once it is done', () => {
        render(PREPARING);
        storage.getPlugin.mockReturnValue(of(OFFLINE));
        poll();
        expect(bannerLines()[0]).toContain('Weather is offline');

        storage.getPlugin.mockReturnValue(of(buildPluginDetail({ current_version: '0.7.0' })));
        poll();
        poll();

        expect(storage.getPlugin).toHaveBeenCalledTimes(3);
        expect(element.querySelector('app-plugin-lifecycle-banner .banner')).toBeNull();
    });

    it('opens the pending package’s review from "Upgrade to <version>…", and polls the upgrade it started', () => {
        const pending = buildPluginDetail({
            current_version: '0.6.0',
            allowed_actions: ['uninstall', 'upgrade', 'purge'],
            pending_package: { id: 12, version: '0.7.0', trust: 'trusted' },
        });
        openReview.mockReturnValue(of({ kind: 'approved', plugin: PREPARING }));
        render(pending);
        storage.getPlugin.mockReturnValue(of(PREPARING));

        expect(headerButtons()).toEqual(['Uninstall…', 'Upgrade to 0.7.0…', 'Delete permanently…']);
        headerButton('Upgrade to 0.7.0…').click();
        refresh();

        expect(openReview).toHaveBeenCalledWith({ packageId: 12 });
        expect(bannerLines()[0]).toContain('Preparing 0.7.0');
        const loads = storage.getPlugin.mock.calls.length;
        poll();
        expect(storage.getPlugin).toHaveBeenCalledTimes(loads + 1);
    });

    it('cancels the upgrade only after confirmation', () => {
        render(PREPARING);

        confirm.mockReturnValueOnce(of(false));
        headerButton('Cancel upgrade').click();
        expect(storage.cancelUpgrade).not.toHaveBeenCalled();

        headerButton('Cancel upgrade').click();
        refresh();

        expect(confirm).toHaveBeenLastCalledWith(
            expect.objectContaining({
                message: 'Cancel the upgrade of Weather to 0.7.0? 0.7.0 is deleted, and Weather goes on with 0.6.0.',
                confirmText: 'Cancel upgrade',
            })
        );
        expect(storage.cancelUpgrade).toHaveBeenCalledWith('weather');
        expect(toast.success).toHaveBeenCalledWith('The upgrade of Weather is cancelled.');
    });

    it('retries a failed upgrade at once, and says why when it is refused', () => {
        render(FAILED);

        headerButton('Retry').click();
        refresh();
        expect(confirm).not.toHaveBeenCalled();
        expect(storage.retryUpgrade).toHaveBeenCalledWith('weather');
        expect(toast.success).toHaveBeenCalledWith('The plugin node tries the upgrade of Weather again.');
        fixture.destroy();

        storage.retryUpgrade.mockReturnValue(
            throwError(
                () =>
                    new HttpErrorResponse({
                        status: 409,
                        error: { status_code: 409, code: 'upgrade_not_retryable', message: 'Refused.' },
                    })
            )
        );
        render(FAILED);
        headerButton('Retry').click();
        refresh();
        expect(toast.error).toHaveBeenCalledWith(PLUGIN_ERROR_MESSAGES.upgrade_not_retryable);
    });

    it('opens the Runtime tab with its backups on "Restore backup…"', () => {
        render(withBackendPackage(FAILED));

        headerButton('Restore backup…').click();
        refresh();
        // The runtime panel loads at its first timer tick.
        vi.advanceTimersByTime(0);
        refresh();

        expect(element.querySelector('app-plugin-runtime-panel')).not.toBeNull();
        expect(element.querySelector('app-plugin-backups')).not.toBeNull();
        expect(storage.listBackups).toHaveBeenCalledWith('weather');
        expect(text(element.querySelector('.runtime__upgrade'))).toBe('Running 0.7.0 → 0.7.1');
    });
});

describe('PluginAdminDetailPageComponent development', () => {
    let fixture: ComponentFixture<PluginAdminDetailPageComponent>;
    let element: HTMLElement;
    let storage: {
        getPlugin: Mock<(identifier: string) => Observable<PluginDetail>>;
        getDevelopment: Mock<(identifier: string) => Observable<PluginDevelopment>>;
        updateDevelopment: Mock<(identifier: string, update: PluginDevelopmentUpdate) => Observable<PluginDevelopment>>;
        getRuntime: Mock<(identifier: string) => Observable<PluginRuntimeResponse>>;
    };

    function inDevelopment(overrides: Partial<PluginDetail> = {}): PluginDetail {
        return { ...withBackend(true), development_mode: true, ...overrides };
    }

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

    function tabLabels(): string[] {
        return Array.from(element.querySelectorAll('.detail__tabs app-tab-button')).map(
            (tab) => tab.textContent?.trim() ?? ''
        );
    }

    function openTab(label: string): void {
        Array.from(element.querySelectorAll('.detail__tabs app-tab-button'))
            .find((tab) => tab.textContent?.trim() === label)!
            .querySelector('button')!
            .click();
        refresh();
    }

    beforeEach(() => {
        vi.useFakeTimers();
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        storage = {
            getPlugin: vi.fn(),
            getDevelopment: vi.fn(() => of(buildPluginDevelopment())),
            updateDevelopment: vi.fn(() => of(buildPluginDevelopment({ target: buildPluginDevelopmentTarget() }))),
            getRuntime: vi.fn(() => of(buildPluginRuntime())),
        };
        TestBed.configureTestingModule({
            imports: [PluginAdminDetailPageComponent],
            providers: [
                provideRouter([]),
                { provide: PluginsAdminStorageService, useValue: storage },
                { provide: PluginDialogsService, useValue: {} },
                { provide: PluginStoreApiService, useValue: {} },
                { provide: ConfirmationDialogService, useValue: { confirm: vi.fn() } },
                { provide: ToastService, useValue: { success: vi.fn(), error: vi.fn() } },
            ],
        });
    });

    afterEach(() => {
        vi.useRealTimers();
        vi.unstubAllGlobals();
    });

    it('offers the Development tab only while the deployment runs in development mode', () => {
        render(inDevelopment());
        expect(tabLabels()).toEqual([
            'Overview',
            'Organizations',
            'Settings',
            'Limits',
            'Runtime',
            'Development',
            'Activity',
        ]);

        fixture.destroy();
        render({ ...withBackend(false), development_mode: true });
        expect(tabLabels()).toEqual(['Overview', 'Organizations', 'Development', 'Activity']);

        fixture.destroy();
        render(withBackend(true));
        expect(tabLabels()).not.toContain('Development');
    });

    it('shows the development panel, and reloads the plugin once its target changed', () => {
        render(inDevelopment());

        openTab('Development');

        expect(storage.getDevelopment).toHaveBeenCalledWith('weather');
        expect(element.querySelector('app-plugin-development-panel')).not.toBeNull();
        const loads = storage.getPlugin.mock.calls.length;

        fixture.debugElement.query(By.directive(PluginDevelopmentPanelComponent)).componentInstance.changed.emit();
        refresh();

        expect(storage.getPlugin.mock.calls.length).toBe(loads + 1);
    });

    it('goes back to Overview when development mode is turned off while the tab is open', () => {
        render(inDevelopment());
        openTab('Development');

        storage.getPlugin.mockReturnValue(of(withBackend(true)));
        fixture.debugElement.query(By.directive(PluginDevelopmentPanelComponent)).componentInstance.changed.emit();
        refresh();

        expect(tabLabels()).not.toContain('Development');
        expect(element.querySelector('app-plugin-development-panel')).toBeNull();
        expect(element.querySelector('.detail__overview')).not.toBeNull();
    });

    it("tells the Runtime tab the development backend's port", () => {
        render(inDevelopment({ development: { backend_port: 8001, spa_port: null } }));

        openTab('Runtime');
        vi.advanceTimersByTime(0);
        refresh();

        expect(element.querySelector('.runtime__development')?.textContent?.trim()).toBe(
            'Requests go to the development backend at host.docker.internal:8001; the installed process still runs hooks.'
        );
    });
});

/** The review dialog: records what it was opened with; the test closes it as the SuperAdmin would. */
class FakePluginDialogs {
    readonly opened: PluginReviewDialogData[] = [];
    readonly uninstallsOpened: PluginUninstallDialogData[] = [];
    private closed = new Subject<PluginReviewDialogResult | undefined>();

    /** Cancelled at once: the page then shows the plugin as it is now. */
    openUninstall(data: PluginUninstallDialogData): Observable<PluginDetail | undefined> {
        this.uninstallsOpened.push(data);
        return of(undefined);
    }

    openReview(data: PluginReviewDialogData): Subject<PluginReviewDialogResult | undefined> {
        this.opened.push(data);
        this.closed = new Subject<PluginReviewDialogResult | undefined>();
        return this.closed;
    }

    close(result: PluginReviewDialogResult | undefined): void {
        this.closed.next(result);
        this.closed.complete();
    }
}

describe('PluginAdminDetailPageComponent update from the market source', () => {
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

    function updateBanner(): HTMLElement | null {
        return element.querySelector('.update');
    }

    function updateButton(): HTMLButtonElement {
        return updateBanner()!.querySelector<HTMLButtonElement>('app-button button')!;
    }

    function blockedReason(): string {
        return text(updateBanner()?.querySelector('.update__blocked'));
    }

    function clickReviewUpdate(): void {
        updateButton().click();
        refresh();
    }

    /** The banner's buttons, as their labels read. */
    function updateActions(): string[] {
        return Array.from(updateBanner()!.querySelectorAll('.update__actions button')).map((button) => text(button));
    }

    function updateAction(label: string): HTMLButtonElement {
        return Array.from(updateBanner()!.querySelectorAll<HTMLButtonElement>('.update__actions button')).find(
            (button) => text(button) === label
        )!;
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

    // No test may leave a request unanswered or send one it did not expect: a waiting button sends nothing.
    afterEach(() => {
        vi.useRealTimers();
        vi.unstubAllGlobals();
        try {
            http.verify();
        } finally {
            TestBed.resetTestingModule();
        }
    });

    it('names the version the source offers, the source and the release date, with Review update', () => {
        render(UPDATABLE);

        expect(text(updateBanner()?.querySelector('.update__line'))).toBe(
            "Version 0.2.0 is available from Beacon market · released Nov 1, 2026 · See what's new Review update"
        );
        expect(updateButton().disabled).toBe(false);
        expect(updateBanner()!.querySelector('.update__blocked')).toBeNull();
    });

    it.each<[string, PluginMarketUpdate, string, string]>([
        [
            'a beta version, saying so',
            buildPluginMarketUpdate({ version: '1.1.0-beta.2', channel: 'beta' }),
            "Beta version 1.1.0-beta.2 is available from Beacon market · released Nov 1, 2026 · See what's new",
            'Downloading beta version 1.1.0-beta.2 from Beacon market…',
        ],
        [
            'a stable version, as a plain version',
            buildPluginMarketUpdate({ version: '1.0.1', channel: 'stable' }),
            "Version 1.0.1 is available from Beacon market · released Nov 1, 2026 · See what's new",
            'Downloading version 1.0.1 from Beacon market…',
        ],
    ])('names %s before it is downloaded, and while it downloads', (_case, update, line, status) => {
        render({ ...UPDATABLE, market_update: update });

        expect(text(updateBanner()?.querySelector('.update__text'))).toBe(line);

        clickReviewUpdate();
        const install = expectInstall();
        expect(text(element.querySelector('.update [role="status"]'))).toBe(status);
        install.flush(buildUpgradePackageReview());
    });

    describe('the stable release offered beside a beta on an automatic source', () => {
        it.each<[string, PluginMarketUpdate, string[]]>([
            ['a coming sync installs it', buildBetaMarketUpdateWithStable(), ['Review update']],
            [
                'its automatic update was held for review',
                buildBetaMarketUpdateWithStable({
                    automatic: buildAutomaticUpdateAttempt({ outcome: 'held' }),
                    will_install_automatically: false,
                }),
                ['Review update', 'Review update to 1.0.1'],
            ],
            [
                'its automatic update failed',
                buildBetaMarketUpdateWithStable({
                    automatic: buildAutomaticUpdateAttempt({ outcome: 'failed', reasons: [], message: null }),
                    will_install_automatically: false,
                }),
                ['Review update', 'Review update to 1.0.1'],
            ],
            [
                'no sync installs it by itself',
                buildBetaMarketUpdateWithStable({ will_install_automatically: false }),
                ['Review update', 'Review update to 1.0.1'],
            ],
            ['there is none', buildPluginMarketUpdate({ version: '1.1.0-beta.2', channel: 'beta' }), ['Review update']],
        ])('offers it for review by hand only when %s does not install it', (_case, update, actions) => {
            render({ ...UPDATABLE, market_update: update });

            expect(updateActions()).toEqual(actions);
        });

        it('downloads the stable release on "Review update to 1.0.1", then opens its upgrade review', () => {
            render({
                ...UPDATABLE,
                market_update: buildBetaMarketUpdateWithStable({
                    automatic: buildAutomaticUpdateAttempt({ outcome: 'held' }),
                    will_install_automatically: false,
                }),
            });

            updateAction('Review update to 1.0.1').click();
            refresh();
            const install = expectInstall();
            expect(install.request.body).toEqual({ source_id: 9, plugin_identifier: 'weather', version: '1.0.1' });
            expect(updateActions()).toEqual(['Review update', 'Downloading…']);
            expect(updateAction('Review update').getAttribute('aria-disabled')).toBe('true');
            expect(text(element.querySelector('.update [role="status"]'))).toBe(
                'Downloading version 1.0.1 from Beacon market…'
            );

            const review = buildUpgradePackageReview({ version: '1.0.1', current_version: '0.1.0' });
            install.flush(review);
            refresh();
            expect(dialogs.opened).toEqual([{ review }]);
        });

        it("waits, as the beta's Review update does, while another version waits for review", () => {
            render({
                ...UPDATABLE,
                pending_package: { id: 31, version: '0.9.0', trust: 'trusted' },
                market_update: buildBetaMarketUpdateWithStable({ will_install_automatically: false }),
            });

            const stableAction = updateAction('Review update to 1.0.1');
            expect(stableAction.disabled).toBe(true);
            expect(stableAction.getAttribute('aria-describedby')).toBe(updateButton().getAttribute('aria-describedby'));
        });
    });

    it("links See what's new to the plugin's page in the Store, where its changelog is", () => {
        render(UPDATABLE);

        const link = Array.from(updateBanner()!.querySelectorAll('a')).find(
            (candidate) => text(candidate) === "See what's new"
        )!;
        expect(link.getAttribute('href')).toBe('/plugin-store/9/weather');
    });

    it.each([
        ['an uploaded plugin', buildPluginDetail({ market_source: null, market_update: null })],
        [
            'a plugin its source offers nothing newer',
            buildPluginDetail({ market_source: buildPluginMarketSourceRef() }),
        ],
        [
            'a plugin whose source was removed',
            buildPluginDetail({
                market_source: buildRemovedMarketSourceRef(),
                market_update: buildPluginMarketUpdate(),
            }),
        ],
    ])('offers no update for %s', (_case, plugin) => {
        render(plugin);

        expect(updateBanner()).toBeNull();
    });

    it('downloads the offered version from the bound source, then opens its upgrade review and shows the upgrade', () => {
        render(UPDATABLE);

        clickReviewUpdate();
        const install = expectInstall();
        expect(install.request.body).toEqual({ source_id: 9, plugin_identifier: 'weather', version: '0.2.0' });
        expect(text(updateButton())).toBe('Downloading…');
        expect(updateButton().getAttribute('aria-disabled')).toBe('true');
        expect(text(element.querySelector('.update [role="status"]'))).toBe(
            'Downloading version 0.2.0 from Beacon market…'
        );

        // A second click while it downloads sends nothing.
        clickReviewUpdate();

        const review = buildUpgradePackageReview({ version: '0.2.0', current_version: '0.1.0' });
        install.flush(review);
        refresh();
        expect(dialogs.opened).toEqual([{ review }]);
        expect(text(updateButton())).toBe('Review update');

        const upgrading = buildPluginDetail({
            open_upgrade: buildPluginUpgrade({ from_version: '0.1.0', to_version: '0.2.0' }),
            upgrade: { to_version: '0.2.0', stage: 'preparing', failed: false },
        });
        getPlugin.mockReturnValue(of(upgrading));
        dialogs.close({ kind: 'approved', plugin: upgrading });
        refresh();

        expect(updateBanner()).toBeNull();
        expect(text(element.querySelector('app-plugin-lifecycle-banner .banner'))).toContain('Preparing 0.2.0');
    });

    it('shows the version waiting for review once its review is closed, and why the button then waits', () => {
        render(UPDATABLE);
        clickReviewUpdate();
        expectInstall().flush(buildUpgradePackageReview({ id: 14, version: '0.2.0', current_version: '0.1.0' }));
        refresh();
        const loads = getPlugin.mock.calls.length;
        getPlugin.mockReturnValue(
            of({ ...UPDATABLE, pending_package: { id: 14, version: '0.2.0', trust: 'trusted' } })
        );

        dialogs.close(undefined);
        refresh();

        expect(getPlugin).toHaveBeenCalledTimes(loads + 1);
        expect(text(element.querySelector('.detail__pending'))).toContain('Version 0.2.0 is waiting for review.');
        expect(updateButton().disabled).toBe(true);
        expect(blockedReason()).toBe('Version 0.2.0 is already waiting for review. Approve or reject it first.');
    });

    it.each([
        [
            'a version is waiting for review',
            { pending_package: { id: 14, version: '0.1.5', trust: 'trusted' as const } },
            'Version 0.1.5 is already waiting for review. Approve or reject it first.',
        ],
        [
            'an upgrade is under way',
            {
                open_upgrade: buildPluginUpgrade({ from_version: '0.1.0', to_version: '0.1.5' }),
                upgrade: { to_version: '0.1.5', stage: 'preparing' as const, failed: false },
            },
            'The upgrade to 0.1.5 is under way. Review the update once it has finished.',
        ],
        [
            "the source's index has expired",
            { market_update: buildPluginMarketUpdate({ index_expired: true }) },
            'The plugin list of Beacon market has expired, so the update cannot be downloaded until the source ' +
                'syncs a fresh one. Go to market sources',
        ],
    ])('waits, saying why, while %s', (_case, overrides: Partial<PluginDetail>, reason) => {
        render({ ...UPDATABLE, ...overrides });

        expect(updateButton().disabled).toBe(true);
        expect(blockedReason()).toBe(reason);
        expect(updateButton().getAttribute('aria-describedby')).toBe(
            updateBanner()!.querySelector('.update__blocked')!.id
        );
    });

    it('links an expired index to the market sources, where the source is synced', () => {
        render({ ...UPDATABLE, market_update: buildPluginMarketUpdate({ index_expired: true }) });

        expect(updateBanner()!.querySelector('.update__blocked a')!.getAttribute('href')).toBe(
            '/workspace/plugin-market/sources'
        );
    });

    it('offers the update again once the open upgrade has failed, as a newer version can replace it', () => {
        render({
            ...UPDATABLE,
            open_upgrade: buildFailedMigrationUpgrade({ from_version: '0.1.0', to_version: '0.1.5' }),
            upgrade: { to_version: '0.1.5', stage: 'migrating', failed: true },
        });

        expect(updateButton().disabled).toBe(false);
        expect(updateBanner()!.querySelector('.update__blocked')).toBeNull();
    });

    it.each([
        ['market_release_revoked', 'Beacon market revoked 0.2.0: it leaks the API key.'],
        ['plugin_version_not_newer', 'weather 0.2.0 is not newer than the installed 0.2.0.'],
    ])('keeps the reason for a %s refusal on screen once the reload withdraws the offer', (code, message) => {
        render(UPDATABLE);
        clickReviewUpdate();
        getPlugin.mockReturnValue(of({ ...UPDATABLE, market_update: null }));

        expectInstall().flush({ status_code: 409, code, message }, { status: 409, statusText: 'Conflict' });
        refresh();

        expect(updateBanner()).toBeNull();
        expect(text(element.querySelector('.update__error[role="alert"]'))).toBe(message);
    });

    it("says why a download was refused, in the server's words, and shows the plugin as it is now", () => {
        render(UPDATABLE);
        clickReviewUpdate();
        const loads = getPlugin.mock.calls.length;
        getPlugin.mockReturnValue(
            of({ ...UPDATABLE, market_update: buildPluginMarketUpdate({ index_expired: true }) })
        );

        expectInstall().flush(
            {
                status_code: 409,
                code: 'market_index_expired',
                message:
                    "Beacon market's index expired on 2026-11-18; sync again once the market publishes a fresh one.",
            },
            { status: 409, statusText: 'Conflict' }
        );
        refresh();

        expect(dialogs.opened).toEqual([]);
        expect(text(element.querySelector('.update__error[role="alert"]'))).toBe(
            "Beacon market's index expired on 2026-11-18; sync again once the market publishes a fresh one."
        );
        expect(getPlugin).toHaveBeenCalledTimes(loads + 1);
        expect(updateButton().disabled).toBe(true);
    });
});

describe('PluginAdminDetailPageComponent revocation by the market', () => {
    const INSTALL_URL = '/api/admin/plugin-store/install/';
    /** Weather 0.1.0 from the Beacon market, which revoked 0.1.0 and offers the newer 0.2.0; granted to 2 orgs. */
    const REVOKED = buildPluginDetail({
        grant_count: 2,
        allowed_actions: ['uninstall', 'purge'],
        market_source: buildPluginMarketSourceRef({ id: 9, name: 'Beacon market', url: 'https://beacon.example/' }),
        market_update: buildPluginMarketUpdate(),
        market_revocation: buildPluginMarketRevocation({
            market_name: 'Beacon market',
            reason: 'Sends the forecast API token to a third party.',
            revoked_at: '2026-11-18T09:00:00Z',
        }),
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

    function warning(): HTMLElement | null {
        return element.querySelector('app-plugin-revocation-banner .revocation');
    }

    function warningLines(): string[] {
        return Array.from(warning()!.querySelectorAll('p')).map((line) => text(line));
    }

    function warningButtons(): string[] {
        return Array.from(warning()!.querySelectorAll('button')).map((button) => text(button));
    }

    function warningButton(label: string): HTMLButtonElement {
        return Array.from(warning()!.querySelectorAll<HTMLButtonElement>('button')).find(
            (button) => text(button) === label
        )!;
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
                {
                    provide: PluginsAdminStorageService,
                    useValue: {
                        getPlugin,
                        listGrants: () => of({ count: 0, next: null, previous: null, results: [] }),
                    },
                },
                { provide: PluginDialogsService, useValue: dialogs },
                { provide: ConfirmationDialogService, useValue: { confirm: vi.fn() } },
                { provide: ToastService, useValue: { success: vi.fn(), warning: vi.fn(), error: vi.fn() } },
            ],
        });
        http = TestBed.inject(HttpTestingController);
    });

    afterEach(() => {
        vi.useRealTimers();
        vi.unstubAllGlobals();
        try {
            http.verify();
        } finally {
            TestBed.resetTestingModule();
        }
    });

    it('says which market revoked the running version, why, when, and what it recommends', () => {
        render(REVOKED);

        expect(warningLines()).toEqual([
            'Revoked by Beacon market',
            'Sends the forecast API token to a third party.',
            'The market revoked Weather 0.1.0 on Nov 18, 2026. It keeps running: EpicStaff never ' +
                'suspends a plugin by itself.',
            'The market recommends 0.2.0.',
        ]);
    });

    it("shows the market's name and reason as text, never as markup", () => {
        render({
            ...REVOKED,
            market_revocation: buildPluginMarketRevocation({
                market_name: '<b>Beacon</b>',
                reason: '<img src=x onerror=alert(1)>',
            }),
        });

        expect(warningLines().slice(0, 2)).toEqual(['Revoked by <b>Beacon</b>', '<img src=x onerror=alert(1)>']);
        expect(warning()!.querySelector('img, b')).toBeNull();
    });

    it("names the warning by the market alone, so the market's reason is not read out as its name", () => {
        render(REVOKED);

        const name = element.querySelector(`#${warning()!.getAttribute('aria-labelledby')}`);
        expect(text(name)).toBe('Revoked by Beacon market');
    });

    it('shows no warning while the market has not revoked the running version', () => {
        render({ ...REVOKED, market_revocation: null });

        expect(warning()).toBeNull();
    });

    it.each<[string, Partial<PluginDetail>, string[]]>([
        ['every action the plugin allows', {}, ['Review update to 0.2.0', 'Suspend in organizations', 'Uninstall…']],
        ['no update offered', { market_update: null }, ['Suspend in organizations', 'Uninstall…']],
        ['no organization to suspend it in', { grant_count: 0 }, ['Review update to 0.2.0', 'Uninstall…']],
        [
            'Uninstall not allowed',
            { allowed_actions: ['purge'] },
            ['Review update to 0.2.0', 'Suspend in organizations'],
        ],
        ['nothing to do from the warning', { market_update: null, grant_count: 0, allowed_actions: [] }, []],
    ])('offers only what applies, with %s, and never a way to dismiss it', (_case, overrides, buttons) => {
        render({ ...REVOKED, ...overrides });

        expect(warningButtons()).toEqual(buttons);
    });

    it.each<[string, PluginMarketUpdate['channel'], string]>([
        ['a beta version, saying so', 'beta', 'Review update to 1.1.0-beta.2 (beta)'],
        ['a stable version, as a plain version', 'stable', 'Review update to 1.1.0-beta.2'],
    ])('offers to review an update to %s', (_case, channel, button) => {
        render({ ...REVOKED, market_update: buildPluginMarketUpdate({ version: '1.1.0-beta.2', channel }) });

        expect(warningButtons()[0]).toBe(button);
    });

    it('downloads the offered version on Review update, as the update banner does', () => {
        render(REVOKED);

        warningButton('Review update to 0.2.0').click();
        refresh();

        const install = http.expectOne((request) => request.method === 'POST' && request.url === INSTALL_URL);
        expect(install.request.body).toEqual({ source_id: 9, plugin_identifier: 'weather', version: '0.2.0' });
        expect(warningButton('Downloading…').getAttribute('aria-disabled')).toBe('true');
        const review = buildUpgradePackageReview({ version: '0.2.0', current_version: '0.1.0' });
        install.flush(review);
        refresh();
        expect(dialogs.opened).toEqual([{ review }]);
    });

    it('makes Review update wait while another version waits for review, pointing at the reason', () => {
        render({ ...REVOKED, pending_package: { id: 14, version: '0.1.5', trust: 'trusted' } });

        const button = warningButton('Review update to 0.2.0');
        expect(button.disabled).toBe(true);
        expect(text(element.querySelector(`#${button.getAttribute('aria-describedby')}`))).toBe(
            'Version 0.1.5 is already waiting for review. Approve or reject it first.'
        );
    });

    it('opens the Organizations tab and brings the grants table into view on Suspend in organizations', () => {
        const scrollIntoView = vi.fn();
        Object.defineProperty(Element.prototype, 'scrollIntoView', { value: scrollIntoView, configurable: true });
        try {
            render(REVOKED);
            expect(element.querySelector('app-plugin-grants-table')).toBeNull();

            warningButton('Suspend in organizations').click();
            refresh();

            const grants = element.querySelector<HTMLElement>('app-plugin-grants-table')!;
            expect(grants).not.toBeNull();
            expect(scrollIntoView).toHaveBeenCalledTimes(1);
            expect(document.activeElement).toBe(grants);
        } finally {
            delete (Element.prototype as Partial<Element>).scrollIntoView;
        }
    });

    it('brings the grants table into view again on each Suspend in organizations, with the tab already open', () => {
        const scrollIntoView = vi.fn();
        Object.defineProperty(Element.prototype, 'scrollIntoView', { value: scrollIntoView, configurable: true });
        try {
            render(REVOKED);
            warningButton('Suspend in organizations').click();
            refresh();

            warningButton('Suspend in organizations').click();
            refresh();

            expect(scrollIntoView).toHaveBeenCalledTimes(2);
        } finally {
            delete (Element.prototype as Partial<Element>).scrollIntoView;
        }
    });

    it('opens the existing uninstall dialog on Uninstall…', () => {
        render(REVOKED);

        warningButton('Uninstall…').click();
        refresh();

        expect(dialogs.uninstallsOpened).toEqual([{ identifier: 'weather', pluginName: 'Weather' }]);
    });

    it.each<[string, Partial<PluginDetail>, string]>([
        [
            'an older replacement, which is never installed',
            {
                market_update: null,
                market_revocation: buildPluginMarketRevocation({
                    replacement_version: '0.0.9',
                    replacement_is_newer: false,
                }),
            },
            'The market recommends 0.0.9, which is older than the installed version; EpicStaff does not downgrade.',
        ],
        [
            'no replacement',
            {
                market_update: null,
                market_revocation: buildPluginMarketRevocation({
                    replacement_version: null,
                    replacement_is_newer: null,
                }),
            },
            'The market names no replacement.',
        ],
        [
            'a removed source',
            {
                market_source: buildRemovedMarketSourceRef(),
                market_update: null,
                market_revocation: buildPluginMarketRevocation({ source_removed: true }),
            },
            'Its source was removed, so it cannot be updated.',
        ],
    ])('says what the plugin can become with %s, and offers no update', (_case, overrides, outlook) => {
        render({ ...REVOKED, ...overrides });

        expect(warningLines()[3]).toBe(outlook);
        expect(warningButtons()).not.toContain('Review update to 0.2.0');
    });
});

describe('PluginAdminDetailPageComponent automatic updates', () => {
    let element: HTMLElement;

    function render(plugin: PluginDetail): void {
        TestBed.configureTestingModule({
            imports: [PluginAdminDetailPageComponent],
            providers: [
                provideRouter([]),
                { provide: PluginsAdminStorageService, useValue: { getPlugin: () => of(plugin) } },
                { provide: PluginDialogsService, useValue: {} },
                { provide: PluginStoreApiService, useValue: {} },
            ],
        });
        const fixture = TestBed.createComponent(PluginAdminDetailPageComponent);
        fixture.componentRef.setInput('identifier', plugin.identifier);
        fixture.detectChanges();
        TestBed.tick();
        fixture.detectChanges();
        element = fixture.nativeElement as HTMLElement;
    }

    function text(node: Element | null | undefined): string {
        return node?.textContent?.replace(/\s+/g, ' ').trim() ?? '';
    }

    function offered(update: Partial<PluginMarketUpdate>): PluginDetail {
        return buildPluginDetail({
            market_source: buildPluginMarketSourceRef(),
            market_update: buildPluginMarketUpdate(update),
        });
    }

    function reasons(): string[] {
        return Array.from(element.querySelectorAll('.update__reasons app-plugin-badge')).map((badge) => text(badge));
    }

    function bannerLines(): string[] {
        return Array.from(element.querySelectorAll('app-plugin-lifecycle-banner .banner')).map((line) => text(line));
    }

    function lastUpgrade(): string {
        return text(element.querySelector('.detail__last-upgrade'));
    }

    beforeEach(() => {
        vi.useFakeTimers();
        vi.setSystemTime(new Date('2026-11-20T10:04:00Z'));
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
    });

    afterEach(() => {
        vi.useRealTimers();
        vi.unstubAllGlobals();
    });

    it.each<[string, Partial<PluginMarketUpdate>, string, string[]]>([
        [
            'a coming sync installs it',
            { policy: 'automatic', will_install_automatically: true },
            'Installs automatically on a coming sync if it asks for nothing new.',
            [],
        ],
        [
            'held for review',
            {
                policy: 'automatic',
                automatic: buildAutomaticUpdateAttempt({
                    reasons: [
                        'outbound_hosts',
                        'migrations',
                        'a_code_added_later',
                    ] as unknown as PluginAutomaticUpdateBlocker[],
                }),
            },
            'Needs review: it was not installed automatically because of:',
            ['New outbound hosts', 'Database migrations', 'a_code_added_later'],
        ],
        [
            'held for review for what the plugin shows',
            {
                policy: 'automatic',
                automatic: buildAutomaticUpdateAttempt({
                    reasons: ['navigation', 'name', 'description', 'publisher', 'icons', 'texts'],
                }),
            },
            'Needs review: it was not installed automatically because of:',
            [
                'App menu changed',
                'Name changed',
                'Description changed',
                'Publisher changed',
                'Icons changed',
                'Texts reworded',
            ],
        ],
        [
            'held for review because the developer built it, where the market built the installed version',
            {
                policy: 'automatic',
                automatic: buildAutomaticUpdateAttempt({ reasons: ['build_origin_changed', 'signer'] }),
            },
            'Needs review: it was not installed automatically because of:',
            ['Now built by the developer', 'Signer changed'],
        ],
        [
            'a stable release a coming sync installs, while a beta is offered',
            buildBetaMarketUpdateWithStable(),
            '1.0.1 will install automatically on a coming sync if it asks for nothing new; beta 1.1.0-beta.2 ' +
                'available.',
            [],
        ],
        [
            'a stable release held for review, while a beta is offered',
            buildBetaMarketUpdateWithStable({
                automatic: buildAutomaticUpdateAttempt({ reasons: ['build_origin_changed'] }),
                will_install_automatically: false,
            }),
            'Needs review: 1.0.1 was not installed automatically because of:',
            ['Now built by the developer'],
        ],
        [
            'a stable release that failed to install, while a beta is offered',
            buildBetaMarketUpdateWithStable({
                automatic: buildAutomaticUpdateAttempt({
                    outcome: 'failed',
                    reasons: [],
                    message: 'The download timed out.',
                }),
                will_install_automatically: false,
            }),
            'Automatic update to 1.0.1 failed: The download timed out. It is not tried again automatically. Review ' +
                'the update to 1.0.1 to install it yourself.',
            [],
        ],
        [
            'a stable release a coming sync installs, while a pre-release labelled stable is offered',
            { ...buildBetaMarketUpdateWithStable(), version: '1.1.0-rc.1', channel: 'stable' },
            '1.0.1 will install automatically on a coming sync if it asks for nothing new; pre-release 1.1.0-rc.1 ' +
                'available.',
            [],
        ],
        [
            'held for review without a reason named',
            { policy: 'automatic', automatic: buildAutomaticUpdateAttempt({ reasons: [] }) },
            'Needs review: it was not installed automatically.',
            [],
        ],
        [
            'failed',
            {
                policy: 'automatic',
                automatic: buildAutomaticUpdateAttempt({
                    outcome: 'failed',
                    reasons: [],
                    message: "The package's SHA-256 does not match the market's.",
                }),
            },
            "Automatic update to 0.2.0 failed: The package's SHA-256 does not match the market's. It is not tried " +
                'again automatically. Review the update to install it yourself.',
            [],
        ],
        [
            'failed without a reason',
            {
                policy: 'automatic',
                automatic: buildAutomaticUpdateAttempt({ outcome: 'failed', reasons: [], message: null }),
            },
            'Automatic update to 0.2.0 failed. It is not tried again automatically. Review the update to install it ' +
                'yourself.',
            [],
        ],
    ])('says what the automatic source did with the offered version: %s', (_case, update, note, labels) => {
        render(offered(update));

        expect(text(element.querySelector('.update__automatic'))).toBe(note);
        expect(reasons()).toEqual(labels);
    });

    it('says nothing of an automatic install while no sync installs the stable release offered beside a beta', () => {
        render(offered(buildBetaMarketUpdateWithStable({ will_install_automatically: false })));

        expect(text(element.querySelector('.update__text'))).toMatch(
            /^Beta version 1\.1\.0-beta\.2 is available from /
        );
        expect(element.querySelector('.update__automatic')).toBeNull();
    });

    it('says nothing of an automatic install while no coming sync installs the version by itself', () => {
        render(offered({ policy: 'automatic', will_install_automatically: false }));

        expect(text(element.querySelector('.update__text'))).toMatch(/^Version 0\.2\.0 is available from /);
        expect(element.querySelector('.update__automatic')).toBeNull();
    });

    it('says nothing about automatic updates for a manual source', () => {
        render(offered({}));

        expect(element.querySelector('.update')).not.toBeNull();
        expect(element.querySelector('.update__automatic')).toBeNull();
    });

    it('says an open upgrade under way was started automatically', () => {
        render(buildPluginDetail({ open_upgrade: buildPluginUpgrade({ automatic: true }) }));

        expect(bannerLines()).toContain(
            'Started automatically: the market source updates this plugin when a version asks for nothing new.'
        );
    });

    describe('a failed automatic upgrade', () => {
        const CANCELS =
            'Started automatically. EpicStaff cancels it by itself within a few minutes, and 0.6.0 runs again.';
        const LEFT_TO_A_SUPERADMIN =
            'Started automatically. A restore of it was started, so EpicStaff does not cancel it by itself and leaves ' +
            'it to a SuperAdmin.';
        const FAILED = buildMigratingUpgrade({
            automatic: true,
            started_by: null,
            failed: true,
            failed_at: '2026-11-20T10:02:00Z',
            last_error: 'The new version did not start.',
        });

        it.each<[string, Partial<PluginUpgrade>, PluginLifecycleAction[], string]>([
            ['with nothing in the way of a cancel', {}, ['cancel_upgrade', 'retry_upgrade', 'purge'], CANCELS],
            [
                'whose restore failed before changing the database',
                {
                    restore: buildPluginRestore({
                        state: 'failed',
                        step: 'verify',
                        last_error: 'The backup is unreadable.',
                        finished_at: '2026-11-20T10:03:00Z',
                    }),
                },
                ['cancel_upgrade', 'retry_upgrade', 'restore_backup', 'purge'],
                CANCELS,
            ],
            ['while a restore of it runs', { restore: buildPluginRestore() }, [], LEFT_TO_A_SUPERADMIN],
            [
                'whose restore failed after changing the database',
                {
                    restore: buildPluginRestore({
                        state: 'failed',
                        step: 'restore',
                        pre_restore_backup_id: 63,
                        last_error: 'pg_restore exited with 1.',
                        finished_at: '2026-11-20T10:03:00Z',
                    }),
                },
                ['restore_backup', 'purge'],
                LEFT_TO_A_SUPERADMIN,
            ],
        ])('promises a cancel only when the server allows one: %s', (_case, upgrade, allowedActions, line) => {
            render(
                buildPluginDetail({
                    state: 'maintenance',
                    allowed_actions: allowedActions,
                    open_upgrade: { ...FAILED, ...upgrade },
                })
            );

            expect(bannerLines()).toContain(line);
        });
    });

    it('says nothing of the kind for an upgrade a person started', () => {
        render(buildPluginDetail({ open_upgrade: buildPluginUpgrade() }));

        expect(bannerLines().some((line) => line.startsWith('Started automatically'))).toBe(false);
    });

    it.each([
        [true, '0.6.0 → 0.7.0 · Upgraded Nov 20, 2026 · Started automatically'],
        [false, '0.6.0 → 0.7.0 · Upgraded Nov 20, 2026'],
    ])('names the last upgrade, and whether it started automatically (%s)', (automatic, line) => {
        render(
            buildPluginDetail({
                last_upgrade: buildPluginUpgrade({
                    stage: 'done',
                    step: null,
                    automatic,
                    finished_at: '2026-11-20T09:00:00Z',
                }),
            })
        );

        expect(lastUpgrade()).toBe(line);
    });
});
