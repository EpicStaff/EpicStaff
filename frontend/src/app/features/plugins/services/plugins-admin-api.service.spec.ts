import { HttpErrorResponse, provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { Observable } from 'rxjs';

import { ConfigService } from '../../../services/config';
import { PluginsAdminApiService } from './plugins-admin-api.service';

type AdminCall = (api: PluginsAdminApiService) => Observable<unknown>;

describe('PluginsAdminApiService', () => {
    let http: HttpTestingController;
    let api: PluginsAdminApiService;

    beforeEach(() => {
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: '/api/' } },
            ],
        });
        http = TestBed.inject(HttpTestingController);
        api = TestBed.inject(PluginsAdminApiService);
    });

    afterEach(() => http.verify());

    it.each<[string, AdminCall, string, string, unknown]>([
        [
            'approve a package with the acknowledgements, baseline and settings',
            (service) =>
                service.approvePackage(12, {
                    access_growth_acknowledged: true,
                    reviewed_against_package_id: 10,
                    settings: { units: 'metric', api_key: 's3cret' },
                }),
            'POST',
            '/api/admin/plugins/packages/12/approve/',
            {
                access_growth_acknowledged: true,
                reviewed_against_package_id: 10,
                settings: { units: 'metric', api_key: 's3cret' },
            },
        ],
        [
            'restore a backup with the phrase exactly as typed',
            (service) => service.restoreBackup('weather', 62, ' restore-weather'),
            'POST',
            '/api/admin/plugins/weather/backups/62/restore/',
            { verification_phrase: ' restore-weather' },
        ],
        [
            'delete a plugin with the phrase exactly as typed',
            (service) => service.purgePlugin('weather', ' purge-weather '),
            'DELETE',
            '/api/admin/plugins/weather/',
            { verification_phrase: ' purge-weather ' },
        ],
        [
            "delete a grant's data with the phrase exactly as typed, keeping the identifier one path segment",
            (service) => service.purgeGrant('my/plugin', 5, 'purge-weather-Acme'),
            'DELETE',
            '/api/admin/plugins/my%2Fplugin/grants/5/',
            { verification_phrase: 'purge-weather-Acme' },
        ],
        [
            'store the development target',
            (service) => service.updateDevelopment('weather', { backend_port: 8001, spa_port: null }),
            'PUT',
            '/api/admin/plugins/weather/development/',
            { backend_port: 8001, spa_port: null },
        ],
    ])('%s', (_label, call, method, url, body) => {
        call(api).subscribe();

        const request = http.expectOne(url);
        request.flush(null);

        expect(request.request.method).toBe(method);
        expect(request.request.body).toEqual(body);
    });

    it('lists the data removals with their filters and page', () => {
        api.listOrgRemovedJobs('weather', {
            state: 'open',
            deletedOrganizations: true,
            page: 2,
            pageSize: 20,
        }).subscribe();
        const request = http.expectOne((candidate) => candidate.url === '/api/admin/plugins/weather/org-removed-jobs/');
        request.flush({ count: 0, next: null, previous: null, results: [] });

        expect(request.request.method).toBe('GET');
        expect(request.request.params.get('state')).toBe('open');
        expect(request.request.params.get('deleted_organizations')).toBe('true');
        expect(request.request.params.get('page')).toBe('2');
        expect(request.request.params.get('page_size')).toBe('20');
    });

    it.each([
        [
            'a JSON error is parsed, so its code is known',
            new Blob(
                [
                    JSON.stringify({
                        type: 'client_error',
                        errors: [
                            {
                                code: 'plugin_development_mode_off',
                                detail: 'Plugin development mode is off on this deployment.',
                                attr: null,
                                context: null,
                            },
                        ],
                    }),
                ],
                { type: 'application/json' }
            ),
            409,
            {
                type: 'client_error',
                errors: [
                    {
                        code: 'plugin_development_mode_off',
                        detail: 'Plugin development mode is off on this deployment.',
                        attr: null,
                        context: null,
                    },
                ],
            },
        ],
        [
            'a body that is not JSON becomes null',
            new Blob(['<html>Bad Gateway</html>'], { type: 'text/html' }),
            502,
            null,
        ],
    ])('a refused runtime file download: %s', async (_label, errorBody, status, expectedError) => {
        const failure = new Promise<unknown>((resolve) =>
            api.downloadDevelopmentRuntimeFile('weather').subscribe({ error: resolve })
        );
        http.expectOne('/api/admin/plugins/weather/development/runtime-file/').flush(errorBody, {
            status,
            statusText: 'Refused',
        });

        const error = await failure;
        expect(error).toBeInstanceOf(HttpErrorResponse);
        expect((error as HttpErrorResponse).status).toBe(status);
        expect((error as HttpErrorResponse).error).toEqual(expectedError);
    });
});
