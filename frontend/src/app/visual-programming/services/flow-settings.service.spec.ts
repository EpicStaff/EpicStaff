import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { FlowEditorPreferences, GetMeResponse } from '@shared/models';

import { ProfileService } from '../../services/auth/profile.service';
import { API_URL, memberOf, ORGANIZATION_A, PROFILE_URL } from '../../services/auth/testing/current-user-fixtures';
import { ConfigService } from '../../services/config';
import { FlowSettingsService } from './flow-settings.service';
import { FlowViewOverrideService } from './flow-view-override.service';
import { FlowViewOverride } from './flow-view-settings-api.service';

const GRAPH_ID = 5;
const OTHER_GRAPH_ID = 6;
const VIEW_SETTINGS_URL = `/api/graphs/${GRAPH_ID}/my-view-settings/`;
const OTHER_VIEW_SETTINGS_URL = `/api/graphs/${OTHER_GRAPH_ID}/my-view-settings/`;
/** The browser's zone in the schedule-zone tests: none of the zones the account or the flow hold. */
const BROWSER_ZONE = 'America/Sao_Paulo';

/** Makes the browser report `zone`; only the reported zone changes, the rest of the options stay real. */
function stubBrowserZone(zone: string): void {
    const resolvedOptions = Intl.DateTimeFormat.prototype.resolvedOptions;
    vi.spyOn(Intl.DateTimeFormat.prototype, 'resolvedOptions').mockImplementation(function (this: Intl.DateTimeFormat) {
        return { ...resolvedOptions.call(this), timeZone: zone };
    });
}

describe('FlowSettingsService', () => {
    let settings: FlowSettingsService;
    let overrides: FlowViewOverrideService;
    let http: HttpTestingController;

    beforeEach(() => {
        localStorage.clear();
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: API_URL } as unknown as ConfigService },
            ],
        });
        settings = TestBed.inject(FlowSettingsService);
        overrides = TestBed.inject(FlowViewOverrideService);
        http = TestBed.inject(HttpTestingController);
        signIn({ edge_style: 'orthogonal', arrow_colors: true, show_minimap: true });
    });

    afterEach(() => {
        http.verify();
        vi.restoreAllMocks();
    });

    /** `general` is merged into the general section the server sends, as it sends it. */
    function signIn(flowEditor: Partial<FlowEditorPreferences>, general: Readonly<Record<string, unknown>> = {}): void {
        const user: GetMeResponse = memberOf(ORGANIZATION_A);
        TestBed.inject(ProfileService).getCurrentUser().subscribe();
        http.expectOne({ method: 'GET', url: PROFILE_URL }).flush({
            ...user,
            preferences: {
                general: { ...user.preferences.general, ...general },
                flow_editor: { ...user.preferences.flow_editor, ...flowEditor },
            },
        });
    }

    function openFlow(stored: FlowViewOverride, graphId = GRAPH_ID): void {
        overrides.load(graphId);
        http.expectOne({ method: 'GET', url: `/api/graphs/${graphId}/my-view-settings/` }).flush({
            settings: stored,
        });
    }

    it('override wins over account and reset drops it', () => {
        openFlow({ edge_style: 'adaptive-curve' });
        expect(settings.edgeStyle()).toBe('adaptive-curve');
        expect(settings.arrowColorsEnabled()).toBe(true);

        settings.setForCurrentFlow({ arrow_colors: false });
        expect(settings.arrowColorsEnabled()).toBe(false);
        const put = http.expectOne({ method: 'PUT', url: VIEW_SETTINGS_URL });
        expect(put.request.body).toEqual({ settings: { edge_style: 'adaptive-curve', arrow_colors: false } });
        put.flush({ settings: { edge_style: 'adaptive-curve', arrow_colors: false } });

        settings.resetCurrentFlow();
        expect(settings.edgeStyle()).toBe('orthogonal');
        expect(settings.arrowColorsEnabled()).toBe(true);
        expect(settings.hasFlowOverride()).toBe(false);
        http.expectOne({ method: 'DELETE', url: VIEW_SETTINGS_URL }).flush(null, { status: 204, statusText: '' });
    });

    it("drops a value set back to the account's, so the flow follows the account for it again", () => {
        openFlow({ edge_style: 'adaptive-curve' });

        settings.setForCurrentFlow({ edge_style: 'orthogonal' });

        expect(settings.hasFlowOverride()).toBe(false);
        http.expectOne({ method: 'DELETE', url: VIEW_SETTINGS_URL }).flush(null, { status: 204, statusText: '' });
    });

    it("does not show the previous flow's override on the next one", () => {
        openFlow({ edge_style: 'adaptive-curve' });

        overrides.load(OTHER_GRAPH_ID);
        expect(settings.edgeStyle()).toBe('orthogonal');
        http.expectOne({ method: 'GET', url: OTHER_VIEW_SETTINGS_URL }).flush({ settings: {} });

        expect(settings.edgeStyle()).toBe('orthogonal');
    });

    it("opens with the account's values when the override cannot be loaded", () => {
        overrides.load(GRAPH_ID);
        http.expectOne({ method: 'GET', url: VIEW_SETTINGS_URL }).flush(
            { type: 'client_error', errors: [{ code: 'not_found', detail: 'Not found.', attr: null, context: null }] },
            { status: 404, statusText: 'Not Found' }
        );

        expect(settings.edgeStyle()).toBe('orthogonal');
    });

    it('sends the saves of quick changes in order, each with the whole override', () => {
        openFlow({});

        settings.setForCurrentFlow({ show_minimap: false });
        settings.setForCurrentFlow({ arrow_colors: false });

        const first = http.expectOne({ method: 'PUT', url: VIEW_SETTINGS_URL });
        expect(first.request.body).toEqual({ settings: { show_minimap: false } });
        first.flush({ settings: { show_minimap: false } });
        const second = http.expectOne({ method: 'PUT', url: VIEW_SETTINGS_URL });
        expect(second.request.body).toEqual({ settings: { show_minimap: false, arrow_colors: false } });
        second.flush({ settings: { show_minimap: false, arrow_colors: false } });

        expect(settings.showMinimap()).toBe(false);
        expect(settings.arrowColorsEnabled()).toBe(false);
    });

    it('changes nothing while no flow is open', () => {
        settings.setForCurrentFlow({ show_minimap: false });

        expect(settings.showMinimap()).toBe(true);
    });

    describe('the zone new schedule triggers open with', () => {
        beforeEach(() => stubBrowserZone(BROWSER_ZONE));

        it("is the flow's own zone when the flow has one", () => {
            openFlow({ default_timezone: 'America/New_York' });

            expect(settings.newScheduleZone()).toBe('America/New_York');
        });

        it("is the browser's zone when the flow has none, whatever timezone the account holds", () => {
            // Neither the display timezone nor a leftover account default timezone may reach a new schedule.
            signIn({}, { display_timezone: 'Asia/Tokyo', default_timezone: 'Asia/Tokyo' });
            openFlow({});

            expect(settings.newScheduleZone()).toBe('America/Sao_Paulo');
        });

        it('stops using the flow zone once the flow is left, so it never reaches another flow', () => {
            openFlow({ default_timezone: 'America/New_York' });

            overrides.clear();

            expect(settings.newScheduleZone()).toBe('America/Sao_Paulo');
            expect(settings.flowScheduleZone()).toBeNull();
        });

        it("keeps a zone picked for the flow even when it is the browser's own, so the flow keeps it in any browser", () => {
            openFlow({});

            settings.setForCurrentFlow({ default_timezone: 'America/Sao_Paulo' });

            const save = http.expectOne({ method: 'PUT', url: VIEW_SETTINGS_URL });
            expect(save.request.body).toEqual({ settings: { default_timezone: 'America/Sao_Paulo' } });
        });
    });
});
