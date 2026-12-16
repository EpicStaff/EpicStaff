import { provideHttpClient, withInterceptors } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { Observable } from 'rxjs';

import { activeOrgInterceptor } from '../../../core/interceptors/active-org.interceptor';
import { ActiveOrgService } from '../../../services/auth/active-org.service';
import { PermissionsService } from '../../../services/auth/permissions.service';
import { ConfigService } from '../../../services/config';
import { buildSuspendPreview } from '../testing/plugin-fixtures';
import { buildStoreOrganization } from '../testing/plugin-store-fixtures';
import { PluginStoreApiService } from './plugin-store-api.service';

type OrganizationCall = (api: PluginStoreApiService, identifier: string) => Observable<unknown>;

describe('PluginStoreApiService: the organization endpoints', () => {
    let http: HttpTestingController;
    let api: PluginStoreApiService;

    beforeEach(() => {
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(withInterceptors([activeOrgInterceptor])),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: '/api/' } },
                { provide: ActiveOrgService, useValue: { activeOrgId: () => 3 } },
                { provide: PermissionsService, useValue: { isSuperadmin: false } },
            ],
        });
        http = TestBed.inject(HttpTestingController);
        api = TestBed.inject(PluginStoreApiService);
    });

    afterEach(() => http.verify());

    it.each<[string, OrganizationCall, string, string, object]>([
        [
            'adds',
            (service, identifier) => service.addToOrganization(identifier),
            'POST',
            '/api/plugins/weather/organization/',
            buildStoreOrganization({ status: 'added' }),
        ],
        [
            'adds back',
            (service, identifier) => service.resumeInOrganization(identifier),
            'POST',
            '/api/plugins/weather/organization/resume/',
            buildStoreOrganization({ status: 'added' }),
        ],
        [
            'previews the removal',
            (service, identifier) => service.organizationRemovalPreview(identifier),
            'GET',
            '/api/plugins/weather/organization/removal-preview/',
            buildSuspendPreview(),
        ],
        [
            'removes',
            (service, identifier) => service.removeFromOrganization(identifier),
            'POST',
            '/api/plugins/weather/organization/remove/',
            buildStoreOrganization({ status: 'suspended' }),
        ],
        [
            'requests',
            (service, identifier) => service.requestPlugin(identifier),
            'POST',
            '/api/plugins/weather/organization/requests/',
            buildStoreOrganization(),
        ],
    ])('%s in the organization worked in, naming only the plugin', (_case, call, method, url, body) => {
        let answer: unknown;

        call(api, 'weather').subscribe((response) => (answer = response));
        const request = http.expectOne(url);
        request.flush(body);

        expect(request.request.method).toBe(method);
        // The server finds the grant in the organization of the header; no grant or organization id goes in the body.
        expect(request.request.headers.get('X-Organization-Id')).toBe('3');
        expect(request.request.body ?? {}).toEqual({});
        expect(answer).toEqual(body);
    });

    it('escapes the plugin identifier in the address', () => {
        api.requestPlugin('my plugin').subscribe();

        http.expectOne('/api/plugins/my%20plugin/organization/requests/').flush(buildStoreOrganization());
    });
});
