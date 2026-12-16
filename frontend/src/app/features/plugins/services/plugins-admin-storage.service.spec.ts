import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';

import { ConfigService } from '../../../services/config';
import { buildPluginDetail, buildPluginMarketDeprecation, buildPluginSummary } from '../testing/plugin-fixtures';
import { PluginsAdminStorageService } from './plugins-admin-storage.service';

describe('PluginsAdminStorageService', () => {
    let http: HttpTestingController;
    let storage: PluginsAdminStorageService;

    beforeEach(() => {
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: '/api/' } },
            ],
        });
        http = TestBed.inject(HttpTestingController);
        storage = TestBed.inject(PluginsAdminStorageService);
    });

    afterEach(() => http.verify());

    it("keeps the market's deprecation and listing on the list row a fresh read of the plugin replaces", () => {
        storage.loadPlugins().subscribe();
        http.expectOne('/api/admin/plugins/').flush([buildPluginSummary()]);

        storage.getPlugin('weather').subscribe();
        const deprecation = buildPluginMarketDeprecation();
        http.expectOne('/api/admin/plugins/weather/').flush(
            buildPluginDetail({ market_deprecation: deprecation, market_listed: false })
        );

        const [row] = storage.plugins();
        expect(row.market_deprecation).toEqual(deprecation);
        expect(row.market_listed).toBe(false);
    });
});
