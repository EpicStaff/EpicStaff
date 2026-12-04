import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';

import { ApiGetRequest } from '../../../core/models/api-request.model';
import { ConfigService } from '../../../services/config';
import { PluginActivityEvent } from '../models/plugin-activity.model';
import { buildPluginActivityEvent } from '../testing/plugin-fixtures';
import { PluginActivityApiService } from './plugin-activity-api.service';

function activityPage(events: PluginActivityEvent[]): ApiGetRequest<PluginActivityEvent> {
    return { count: events.length, next: null, previous: null, results: events };
}

describe('PluginActivityApiService', () => {
    let http: HttpTestingController;
    let api: PluginActivityApiService;

    beforeEach(() => {
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: '/api/' } },
            ],
        });
        http = TestBed.inject(HttpTestingController);
        api = TestBed.inject(PluginActivityApiService);
    });

    afterEach(() => http.verify());

    it('sends the page and filters, keeping the plugin identifier one path segment', () => {
        api.listOrganizationActivity({ page: 2, pageSize: 50, plugin: 'weather', action: 'api_request' }).subscribe();
        const organization = http.expectOne((candidate) => candidate.url === '/api/plugins/activity/');
        organization.flush(activityPage([buildPluginActivityEvent()]));

        expect(organization.request.params.keys().sort()).toEqual(['action', 'page', 'page_size', 'plugin']);
        expect(organization.request.params.get('page')).toBe('2');
        expect(organization.request.params.get('page_size')).toBe('50');
        expect(organization.request.params.get('plugin')).toBe('weather');
        expect(organization.request.params.get('action')).toBe('api_request');

        api.listPluginActivity('../x', { page: 3, pageSize: 20, organizationId: 7 }).subscribe();
        const plugin = http.expectOne((candidate) => candidate.url === '/api/admin/plugins/..%2Fx/activity/');
        plugin.flush(activityPage([]));

        expect(plugin.request.params.get('page')).toBe('3');
        expect(plugin.request.params.get('page_size')).toBe('20');
        expect(plugin.request.params.get('organization_id')).toBe('7');
    });
});
