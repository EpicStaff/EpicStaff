import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { By } from '@angular/platform-browser';

import { ProfileService } from '../../../services/auth/profile.service';
import { API_URL, memberOf, ORGANIZATION_A, PROFILE_URL } from '../../../services/auth/testing/current-user-fixtures';
import { ConfigService } from '../../../services/config';
import { provideFakeDialogRef } from '../../../shared/components/dialog-shell/testing/fake-dialog-ref';
import { FlowSettingsService } from '../../services/flow-settings.service';
import { FlowViewOverrideService } from '../../services/flow-view-override.service';
import { FlowViewOverride } from '../../services/flow-view-settings-api.service';
import { FlowSettingsPanelComponent } from './flow-settings-panel.component';

const VIEW_SETTINGS_URL = '/api/graphs/5/my-view-settings/';
/** The browser's zone: none of the zones the flow holds. */
const BROWSER_ZONE = 'America/Sao_Paulo';

/** Makes the browser report `zone`; only the reported zone changes, the rest of the options stay real. */
function stubBrowserZone(zone: string): void {
    const resolvedOptions = Intl.DateTimeFormat.prototype.resolvedOptions;
    vi.spyOn(Intl.DateTimeFormat.prototype, 'resolvedOptions').mockImplementation(function (this: Intl.DateTimeFormat) {
        return { ...resolvedOptions.call(this), timeZone: zone };
    });
}

describe('FlowSettingsPanelComponent', () => {
    let fixture: ComponentFixture<FlowSettingsPanelComponent>;
    let http: HttpTestingController;

    beforeEach(() => {
        localStorage.clear();
        stubBrowserZone(BROWSER_ZONE);
        // jsdom has no ResizeObserver; the reset button watches its own width for a cut-short label.
        vi.stubGlobal(
            'ResizeObserver',
            class {
                observe(): void {}
                unobserve(): void {}
                disconnect(): void {}
            }
        );
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: API_URL } as unknown as ConfigService },
                provideFakeDialogRef(),
            ],
        });
        http = TestBed.inject(HttpTestingController);
    });

    afterEach(() => {
        // The header's close icon loads its svg; only the view-settings requests are under test.
        http.match((request) => request.url.startsWith('assets/'));
        http.verify();
        vi.unstubAllGlobals();
        vi.restoreAllMocks();
        document.querySelectorAll('.cdk-overlay-container').forEach((element) => element.remove());
    });

    /** Opens the panel on flow 5, holding `stored`, for a signed-in user. */
    function render(stored: FlowViewOverride = {}): void {
        TestBed.inject(ProfileService).getCurrentUser().subscribe();
        http.expectOne({ method: 'GET', url: PROFILE_URL }).flush(memberOf(ORGANIZATION_A));
        TestBed.inject(FlowViewOverrideService).load(5);
        http.expectOne({ method: 'GET', url: VIEW_SETTINGS_URL }).flush({ settings: stored });
        fixture = TestBed.createComponent(FlowSettingsPanelComponent);
        fixture.detectChanges();
    }

    function toggle(label: string): HTMLInputElement {
        const row = fixture.debugElement
            .queryAll(By.css('.form-section--toggle'))
            .find((section) => section.nativeElement.textContent.includes(label))!;
        return row.nativeElement.querySelector('input[type="checkbox"]');
    }

    function resetButton(): HTMLButtonElement | null {
        return (
            fixture.debugElement
                .queryAll(By.css('footer button'))
                .find((button) => button.nativeElement.textContent.includes('Reset to my defaults'))?.nativeElement ??
            null
        );
    }

    function pickZone(label: string): void {
        fixture.nativeElement.querySelector('app-timezone-selector .tz-selector__btn').click();
        fixture.detectChanges();
        const option = Array.from(document.querySelectorAll<HTMLElement>('.tz-selector__option')).find(
            (element) => element.querySelector('.tz-selector__iana')?.textContent?.trim() === label
        )!;
        option.click();
        fixture.detectChanges();
    }

    it.each([
        ['Always show node numbers', 'alwaysShowNodeNumbers', 'always_show_node_numbers'],
        ['Highlight unused nodes', 'highlightUnusedNodes', 'highlight_unused_nodes'],
    ] as const)('"%s" changes the %s setting of this flow only', (label, setting, key) => {
        render();
        const settings = TestBed.inject(FlowSettingsService);

        toggle(label).click();
        fixture.detectChanges();

        expect(settings[setting]()).toBe(true);
        const save = http.expectOne({ method: 'PUT', url: VIEW_SETTINGS_URL });
        expect(save.request.body).toEqual({ settings: { [key]: true } });
    });

    it("reset removes the flow's own settings and brings back the account's", () => {
        render({ highlight_unused_nodes: true, default_timezone: 'Asia/Tokyo' });
        expect(toggle('Highlight unused nodes').checked).toBe(true);

        resetButton()!.click();
        fixture.detectChanges();

        http.expectOne({ method: 'DELETE', url: VIEW_SETTINGS_URL }).flush(null, { status: 204, statusText: '' });
        expect(toggle('Highlight unused nodes').checked).toBe(false);
        expect(TestBed.inject(FlowSettingsService).newScheduleZone()).toBe('America/Sao_Paulo');
    });

    describe('timezone for new schedule triggers', () => {
        it("saves a picked zone as this flow's own", () => {
            render({ arrow_colors: false });

            pickZone('Asia/Tokyo');

            const save = http.expectOne({ method: 'PUT', url: VIEW_SETTINGS_URL });
            expect(save.request.body).toEqual({ settings: { arrow_colors: false, default_timezone: 'Asia/Tokyo' } });
            save.flush({ settings: { arrow_colors: false, default_timezone: 'Asia/Tokyo' } });
            expect(TestBed.inject(FlowSettingsService).newScheduleZone()).toBe('Asia/Tokyo');
        });

        it("the browser option removes the flow's zone and keeps its other settings", () => {
            render({ arrow_colors: false, default_timezone: 'Asia/Tokyo' });

            pickZone('Use browser timezone (America/Sao_Paulo)');

            const save = http.expectOne({ method: 'PUT', url: VIEW_SETTINGS_URL });
            expect(save.request.body).toEqual({ settings: { arrow_colors: false } });
            save.flush({ settings: { arrow_colors: false } });
            expect(TestBed.inject(FlowSettingsService).newScheduleZone()).toBe('America/Sao_Paulo');
        });
    });
});
