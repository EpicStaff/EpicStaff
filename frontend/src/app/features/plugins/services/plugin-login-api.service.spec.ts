import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';

import { ConfigService } from '../../../services/config';
import { PluginLoginApiService } from './plugin-login-api.service';

describe('PluginLoginApiService', () => {
    let http: HttpTestingController;
    let api: PluginLoginApiService;

    beforeEach(() => {
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: '/api/' } },
            ],
        });
        http = TestBed.inject(HttpTestingController);
        api = TestBed.inject(PluginLoginApiService);
    });

    afterEach(() => http.verify());

    it('gets the login organizations of the plugin, keeping its identifier one path segment', () => {
        api.loginOrganizations('../x').subscribe();

        const request = http.expectOne('/api/plugins/..%2Fx/login-organizations/');
        request.flush({});

        expect(request.request.method).toBe('GET');
    });
});
