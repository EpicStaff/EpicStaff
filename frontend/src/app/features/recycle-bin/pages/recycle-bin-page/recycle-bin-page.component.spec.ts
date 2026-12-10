import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { Component, input, signal, WritableSignal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { provideRouter, Router, Routes } from '@angular/router';
import { RouterTestingHarness } from '@angular/router/testing';
import { ConfirmationDialogData, ConfirmationDialogService, ConfirmationResult } from '@shared/components';
import { ActionCode, ResourceCode } from '@shared/models';
import { Observable, of } from 'rxjs';

import { PermissionsService } from '../../../../services/auth/permissions.service';
import { ConfigService } from '../../../../services/config';
import { ToastService } from '../../../../services/notifications';
import { RecycleBinSettingsService } from '../../../../services/recycle-bin';
import { RecycleBinTabKey } from '../../models/recycle-bin.model';
import { RECYCLE_BIN_ROUTES } from '../../recycle-bin.routes';

const API_URL = 'http://api/';

// jsdom has no ResizeObserver; the overflow directive in the header only needs it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

@Component({ selector: 'app-recycle-bin-tab', template: '' })
class RecycleBinTabStubComponent {
    readonly recycleBinTab = input<RecycleBinTabKey>();
}

/** The real routes with the tab component swapped for a stub, so no tab loads its list. */
function routesWithStubTabs(): Routes {
    const [pageRoute] = RECYCLE_BIN_ROUTES;
    return [
        {
            ...pageRoute,
            children: pageRoute.children?.map((child) =>
                child.component ? { ...child, component: RecycleBinTabStubComponent } : child
            ),
        },
    ];
}

describe('RecycleBinPageComponent', () => {
    let readable: ResourceCode[];
    let deletable: ResourceCode[];
    let superadmin: WritableSignal<boolean>;
    let confirm: ReturnType<typeof vi.fn<(options: ConfirmationDialogData) => Observable<ConfirmationResult>>>;
    let httpTesting: HttpTestingController;

    beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
    afterEach(() => {
        httpTesting.verify();
        vi.unstubAllGlobals();
    });

    beforeEach(() => {
        readable = [];
        deletable = [];
        superadmin = signal(false);
        confirm = vi.fn(() => of<ConfirmationResult>(true));
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: API_URL } },
                provideRouter([
                    { path: 'recycle-bin', children: routesWithStubTabs() },
                    { path: 'profile', component: RecycleBinTabStubComponent },
                ]),
                {
                    provide: PermissionsService,
                    useValue: {
                        // Like the real service: a superadmin can do everything.
                        can: (resource: ResourceCode, action: ActionCode) =>
                            superadmin() ||
                            (action === ActionCode.Read && readable.includes(resource)) ||
                            (action === ActionCode.Delete && deletable.includes(resource)),
                        get isSuperadmin(): boolean {
                            return superadmin();
                        },
                        resolveDefaultRoute: () => '/profile',
                    },
                },
                { provide: RecycleBinSettingsService, useValue: { retentionDays: signal(7) } },
                { provide: ConfirmationDialogService, useValue: { confirm } },
                { provide: ToastService, useValue: { success: vi.fn(), error: vi.fn(), warning: vi.fn() } },
            ],
        });
        httpTesting = TestBed.inject(HttpTestingController);
    });

    async function open(url: string): Promise<RouterTestingHarness> {
        const harness = await RouterTestingHarness.create();
        await harness.navigateByUrl(url);
        return harness;
    }

    it('opens the first readable tab and shows only the tabs the user can read', async () => {
        readable = [ResourceCode.Files, ResourceCode.Flows];
        const harness = await open('/recycle-bin');

        expect(TestBed.inject(Router).url).toBe('/recycle-bin/flows');
        const tabLabels = Array.from(
            harness.routeNativeElement?.querySelectorAll('app-route-tabs .route-tab') ?? [],
            (tab) => tab.textContent?.trim()
        );
        // Flow versions share the Flows permission.
        expect(tabLabels).toEqual(['Flows', 'Flow versions', 'Files']);
    });

    it('falls back to the default route without any readable tab', async () => {
        await open('/recycle-bin');
        expect(TestBed.inject(Router).url).toBe('/profile');
    });

    it('lets only a superadmin empty the bin, and only after the typed-phrase confirmation', async () => {
        readable = [ResourceCode.Flows];
        deletable = [ResourceCode.Flows];
        const harness = await open('/recycle-bin/flows');
        const emptyBinButton = (): HTMLElement | null =>
            harness.routeNativeElement?.querySelector<HTMLElement>('.empty-bin-btn button') ?? null;
        expect(emptyBinButton()).toBeNull();

        superadmin.set(true);
        harness.detectChanges();
        confirm.mockReturnValueOnce(of<ConfirmationResult>(false));
        emptyBinButton()?.click();
        httpTesting.expectNone({ method: 'POST' });

        emptyBinButton()?.click();
        expect(confirm.mock.calls[1][0]).toMatchObject({ verification: { phrase: 'empty-recycle-bin' } });
        httpTesting
            .expectOne({ method: 'POST', url: `${API_URL}recycle-bin/empty/` })
            .flush({ purged_count: 3, failed: [], remaining: 0 });
    });
});
