import { signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { of } from 'rxjs';

import { ToastService } from '../../../../services/notifications';
import { PluginMarketUpdate, PluginSummary } from '../../models/plugin-admin.model';
import { PluginDialogsService } from '../../services/plugin-dialogs.service';
import { PluginsAdminStorageService } from '../../services/plugins-admin-storage.service';
import {
    buildAutomaticUpdateAttempt,
    buildBetaMarketUpdateWithStable,
    buildPluginMarketDeprecation,
    buildPluginMarketRevocation,
    buildPluginMarketSourceRef,
    buildPluginMarketUpdate,
    buildPluginSummary,
} from '../../testing/plugin-fixtures';
import { PluginsAdminPageComponent } from './plugins-admin-page.component';

class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

describe('PluginsAdminPageComponent', () => {
    let fixture: ComponentFixture<PluginsAdminPageComponent>;
    let element: HTMLElement;

    function render(plugins: PluginSummary[]): void {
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
        fixture = TestBed.createComponent(PluginsAdminPageComponent);
        element = fixture.nativeElement as HTMLElement;
        fixture.detectChanges();
    }

    /** The badges of the State cell of the plugin's row. */
    function stateBadges(name: string): string[] {
        const row = Array.from(element.querySelectorAll('.table-body .table-row')).find((candidate) =>
            candidate.textContent?.includes(name)
        )!;
        return Array.from(row.querySelectorAll('.state-badges app-plugin-badge')).map(
            (badge) => badge.textContent?.trim() ?? ''
        );
    }

    function stateCell(name: string): Element {
        const row = Array.from(element.querySelectorAll('.table-body .table-row')).find((candidate) =>
            candidate.textContent?.includes(name)
        )!;
        return row.querySelector('.state-badges')!;
    }

    beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));

    afterEach(() => vi.unstubAllGlobals());

    it('names an uninstalled and a deleting plugin, and marks one that needs attention', () => {
        render([
            buildPluginSummary({ identifier: 'atlas', name: 'Atlas' }),
            buildPluginSummary({
                identifier: 'beacon',
                name: 'Beacon',
                state: 'uninstalling',
                purge_after: '2026-11-20T09:00:00Z',
            }),
            buildPluginSummary({ identifier: 'comet', name: 'Comet', state: 'purging', needs_attention: true }),
        ]);

        expect(stateBadges('Atlas')).toEqual(['Running']);
        expect(stateBadges('Beacon')).toEqual(['Uninstalled']);
        expect(stateBadges('Comet')).toEqual(['Deleting', 'Needs attention']);
    });

    it('marks a plugin in development, as the server reports it', () => {
        render([
            buildPluginSummary({ identifier: 'atlas', name: 'Atlas' }),
            buildPluginSummary({
                identifier: 'beacon',
                name: 'Beacon',
                development: { backend_port: 8001, spa_port: null },
            }),
        ]);

        expect(stateBadges('Atlas')).toEqual(['Running']);
        expect(stateBadges('Beacon')).toEqual(['Running', 'Development']);
    });

    it('names each moment of an upgrade, and marks a failed one', () => {
        render([
            buildPluginSummary({
                identifier: 'atlas',
                name: 'Atlas',
                upgrade: { to_version: '0.7.0', stage: 'preparing', failed: false },
            }),
            buildPluginSummary({
                identifier: 'beacon',
                name: 'Beacon',
                state: 'maintenance',
                upgrade: { to_version: '0.7.0', stage: 'migrating', failed: false },
            }),
            buildPluginSummary({
                identifier: 'comet',
                name: 'Comet',
                state: 'maintenance',
                needs_attention: true,
                upgrade: { to_version: '0.7.1', stage: 'migrating', failed: true },
            }),
            buildPluginSummary({
                identifier: 'delta',
                name: 'Delta',
                upgrade: { to_version: '2.0.0', stage: 'migrating', failed: false },
            }),
            buildPluginSummary({ identifier: 'echo', name: 'Echo', trust: null, state: 'uploaded' }),
        ]);

        expect(stateBadges('Atlas')).toEqual(['Running', 'Preparing 0.7.0']);
        expect(stateBadges('Beacon')).toEqual(['Maintenance']);
        expect(stateBadges('Comet')).toEqual(['Maintenance', 'Upgrade failed', 'Needs attention']);
        expect(stateBadges('Delta')).toEqual(['Running', 'Upgrading to 2.0.0']);
        expect(stateBadges('Echo')).toEqual(['Awaiting review']);
    });

    it('marks a plugin whose market source offers a newer version, naming the version', () => {
        render([
            buildPluginSummary({
                identifier: 'atlas',
                name: 'Atlas',
                market_source: buildPluginMarketSourceRef(),
                market_update: buildPluginMarketUpdate({ version: '0.2.0' }),
            }),
            buildPluginSummary({
                identifier: 'beacon',
                name: 'Beacon',
                market_source: buildPluginMarketSourceRef(),
                market_update: buildPluginMarketUpdate({ version: '1.4.0', index_expired: true }),
            }),
            buildPluginSummary({ identifier: 'comet', name: 'Comet', market_source: buildPluginMarketSourceRef() }),
        ]);

        expect(stateBadges('Atlas')).toEqual(['Running', 'Update available · 0.2.0']);
        // Offered while the index has expired too; the plugin's page says why it cannot be installed yet.
        expect(stateBadges('Beacon')).toEqual(['Running', 'Update available · 1.4.0']);
        expect(stateBadges('Comet')).toEqual(['Running']);
    });

    it.each<[string, Partial<PluginMarketUpdate>, string]>([
        ['a manual source', {}, 'Update available · 0.2.0'],
        [
            'a beta version, before it is downloaded',
            { version: '1.1.0-beta.2', channel: 'beta' },
            'Beta update available · 1.1.0-beta.2',
        ],
        [
            'an automatic source whose coming sync installs it',
            { policy: 'automatic', will_install_automatically: true },
            'Update available · 0.2.0 — installs automatically on a coming sync',
        ],
        [
            'an automatic source that will not install it by itself',
            { policy: 'automatic', will_install_automatically: false },
            'Update available · 0.2.0',
        ],
        [
            'an automatic source that held it for review',
            { policy: 'automatic', automatic: buildAutomaticUpdateAttempt({ outcome: 'held' }) },
            'Update available · 0.2.0 — needs review',
        ],
        [
            'an automatic source whose update failed',
            {
                policy: 'automatic',
                automatic: buildAutomaticUpdateAttempt({ outcome: 'failed', reasons: [], message: 'Download failed.' }),
            },
            'Automatic update to 0.2.0 failed',
        ],
        [
            'an automatic source offering a beta, whose stable release a coming sync installs',
            buildBetaMarketUpdateWithStable(),
            'Update 1.0.1 installs automatically · beta 1.1.0-beta.2 available',
        ],
        [
            'an automatic source offering a beta, whose stable release was held for review',
            buildBetaMarketUpdateWithStable({
                automatic: buildAutomaticUpdateAttempt({ outcome: 'held' }),
                will_install_automatically: false,
            }),
            'Update 1.0.1 needs review · beta 1.1.0-beta.2 available',
        ],
        [
            'an automatic source offering a beta, whose stable release failed to install',
            buildBetaMarketUpdateWithStable({
                automatic: buildAutomaticUpdateAttempt({ outcome: 'failed', reasons: [], message: 'Download failed.' }),
                will_install_automatically: false,
            }),
            'Automatic update to 1.0.1 failed · beta 1.1.0-beta.2 available',
        ],
        [
            'an automatic source offering a pre-release it labels stable',
            { ...buildBetaMarketUpdateWithStable(), version: '1.1.0-rc.1', channel: 'stable' },
            'Update 1.0.1 installs automatically · pre-release 1.1.0-rc.1 available',
        ],
    ])('says how the offered version updates for %s', (_case, update, badge) => {
        render([
            buildPluginSummary({
                identifier: 'atlas',
                name: 'Atlas',
                market_source: buildPluginMarketSourceRef(),
                market_update: buildPluginMarketUpdate(update),
            }),
        ]);

        expect(stateBadges('Atlas')).toEqual(['Running', badge]);
    });

    it('marks a plugin whose running version the market revoked, with the reason next to it', () => {
        render([
            buildPluginSummary({
                identifier: 'atlas',
                name: 'Atlas',
                market_source: buildPluginMarketSourceRef(),
                market_revocation: buildPluginMarketRevocation({
                    market_name: 'Beacon market',
                    reason: 'Leaks the API key.',
                }),
            }),
            buildPluginSummary({ identifier: 'comet', name: 'Comet', market_source: buildPluginMarketSourceRef() }),
        ]);

        expect(stateBadges('Atlas')).toEqual(['Running', 'Revoked by Beacon market']);
        expect(stateCell('Atlas').querySelector('.revocation-reason')?.textContent?.trim()).toBe('Leaks the API key.');
        expect(stateBadges('Comet')).toEqual(['Running']);
        expect(stateCell('Comet').querySelector('.revocation-reason')).toBeNull();
    });

    it("shows the market's name and reason as text, never as markup", () => {
        render([
            buildPluginSummary({
                identifier: 'atlas',
                name: 'Atlas',
                market_revocation: buildPluginMarketRevocation({
                    market_name: '<b>Beacon</b>',
                    reason: '<img src=x onerror=alert(1)>',
                }),
            }),
        ]);

        expect(stateBadges('Atlas')).toEqual(['Running', 'Revoked by <b>Beacon</b>']);
        expect(stateCell('Atlas').querySelector('.revocation-reason')?.textContent?.trim()).toBe(
            '<img src=x onerror=alert(1)>'
        );
        expect(stateCell('Atlas').querySelector('img, b')).toBeNull();
    });

    it('marks a plugin whose running version the market deprecated, with its message', () => {
        render([
            buildPluginSummary({
                identifier: 'atlas',
                name: 'Atlas',
                market_source: buildPluginMarketSourceRef(),
                market_deprecation: buildPluginMarketDeprecation({ market_name: 'Beacon market' }),
            }),
            buildPluginSummary({ identifier: 'comet', name: 'Comet', market_source: buildPluginMarketSourceRef() }),
        ]);

        expect(stateCell('Atlas').querySelector('app-plugin-deprecation-notice')?.textContent?.trim()).toBe(
            'Version 0.1.0 is deprecated by Beacon market: Use Weather Pro instead.'
        );
        expect(stateCell('Comet').querySelector('app-plugin-deprecation-notice')).toBeNull();
    });
});
