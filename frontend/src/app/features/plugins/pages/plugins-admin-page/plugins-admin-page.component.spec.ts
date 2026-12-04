import { signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { of } from 'rxjs';

import { ToastService } from '../../../../services/notifications';
import { PluginSummary } from '../../models/plugin-admin.model';
import { PluginDialogsService } from '../../services/plugin-dialogs.service';
import { PluginsAdminStorageService } from '../../services/plugins-admin-storage.service';
import { buildPluginMarketRevocation, buildPluginSummary } from '../../testing/plugin-fixtures';
import { PluginsAdminPageComponent } from './plugins-admin-page.component';

class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

describe('PluginsAdminPageComponent', () => {
    function render(plugins: PluginSummary[]): HTMLElement {
        TestBed.configureTestingModule({
            imports: [PluginsAdminPageComponent],
            providers: [
                provideRouter([]),
                {
                    provide: PluginsAdminStorageService,
                    useValue: { plugins: signal(plugins), isLoading: signal(false), loadPlugins: () => of(plugins) },
                },
                { provide: PluginDialogsService, useValue: {} },
                { provide: ToastService, useValue: { error: vi.fn() } },
            ],
        });
        const fixture = TestBed.createComponent(PluginsAdminPageComponent);
        fixture.detectChanges();
        return fixture.nativeElement as HTMLElement;
    }

    beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));

    afterEach(() => vi.unstubAllGlobals());

    it("shows the revoking market's name and reason as text, never as markup", () => {
        const element = render([
            buildPluginSummary({
                identifier: 'atlas',
                name: 'Atlas',
                market_revocation: buildPluginMarketRevocation({
                    market_name: '<b>Beacon</b>',
                    reason: '<img src=x onerror=alert(1)>',
                }),
            }),
        ]);

        const stateCell = element.querySelector('.table-body .table-row .state-badges')!;
        expect(stateCell.textContent).toContain('Revoked by <b>Beacon</b>');
        expect(stateCell.querySelector('.revocation-reason')?.textContent?.trim()).toBe('<img src=x onerror=alert(1)>');
        expect(stateCell.querySelector('img, b')).toBeNull();
    });
});
