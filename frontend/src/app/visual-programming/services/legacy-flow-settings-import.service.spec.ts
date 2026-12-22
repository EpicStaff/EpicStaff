import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { FlowEditorPreferences, GetMeResponse } from '@shared/models';

import { ProfileService } from '../../services/auth/profile.service';
import { API_URL, memberOf, ORGANIZATION_A, PROFILE_URL } from '../../services/auth/testing/current-user-fixtures';
import { ConfigService } from '../../services/config';
import { LEGACY_FLOW_SETTINGS_KEY, LegacyFlowSettingsImportService } from './legacy-flow-settings-import.service';

const FLOW_EDITOR_URL = '/api/profile/preferences/flow_editor/';

describe('LegacyFlowSettingsImportService', () => {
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
        http = TestBed.inject(HttpTestingController);
    });

    afterEach(() => http.verify());

    function storeLegacy(value: unknown): void {
        localStorage.setItem(LEGACY_FLOW_SETTINGS_KEY, typeof value === 'string' ? value : JSON.stringify(value));
    }

    function signIn(flowEditor: Partial<FlowEditorPreferences> = {}, id = 7): void {
        const user: GetMeResponse = memberOf(ORGANIZATION_A);
        TestBed.inject(ProfileService).getCurrentUser().subscribe();
        http.expectOne({ method: 'GET', url: PROFILE_URL }).flush({
            ...user,
            id,
            preferences: {
                general: user.preferences.general,
                flow_editor: { ...user.preferences.flow_editor, ...flowEditor },
            },
        });
        TestBed.tick();
    }

    function startImport(): void {
        TestBed.inject(LegacyFlowSettingsImportService).start();
        TestBed.tick();
    }

    // The legacy timezone goes with the key: http.verify() fails on any save besides the flow_editor one.
    it('imports the legacy flow-settings key once and removes it', () => {
        storeLegacy({
            arrowColors: false,
            showInputsOutputs: false,
            edgeStyle: 'adaptive-curve',
            alwaysShowNodeNumbers: true,
            highlightUnusedNodes: false,
            timezone: 'America/New_York',
        });
        startImport();
        signIn();

        const save = http.expectOne({ method: 'PATCH', url: FLOW_EDITOR_URL });
        // Only what differs from the defaults: an untouched value keeps following them.
        expect(save.request.body).toEqual({
            arrow_colors: false,
            edge_style: 'adaptive-curve',
            always_show_node_numbers: true,
        });
        expect(localStorage.getItem(LEGACY_FLOW_SETTINGS_KEY)).not.toBeNull();
        save.flush({});
        expect(localStorage.getItem(LEGACY_FLOW_SETTINGS_KEY)).toBeNull();

        // A reload of the profile, still with default values, moves nothing again.
        signIn();
    });

    it('saves nothing from a legacy timezone alone, and removes the key', () => {
        storeLegacy({ timezone: 'America/New_York' });
        startImport();
        signIn();

        expect(localStorage.getItem(LEGACY_FLOW_SETTINGS_KEY)).toBeNull();
    });

    it('keeps account values when the account already has flow_editor values', () => {
        storeLegacy({ edgeStyle: 'adaptive-curve', timezone: 'America/New_York' });
        startImport();
        signIn({ show_minimap: false });

        expect(localStorage.getItem(LEGACY_FLOW_SETTINGS_KEY)).toBeNull();
    });

    it('keeps the key for the next load when the save fails', () => {
        storeLegacy({ arrowColors: false });
        startImport();
        signIn();

        http.expectOne({ method: 'PATCH', url: FLOW_EDITOR_URL }).flush(
            { type: 'server_error', errors: [{ code: 'unknown', detail: 'Server error', attr: null, context: null }] },
            { status: 500, statusText: 'Server Error' }
        );

        expect(localStorage.getItem(LEGACY_FLOW_SETTINGS_KEY)).not.toBeNull();
    });

    it.each([
        ['a value of the wrong type', { arrowColors: 'false', edgeStyle: 'bezier', timezone: 42 }],
        ['not JSON', '{oops'],
        ['not an object', '[true]'],
    ])('moves nothing from %s, and removes the key', (_case, stored) => {
        storeLegacy(stored);
        startImport();
        signIn();

        expect(localStorage.getItem(LEGACY_FLOW_SETTINGS_KEY)).toBeNull();
    });
});
