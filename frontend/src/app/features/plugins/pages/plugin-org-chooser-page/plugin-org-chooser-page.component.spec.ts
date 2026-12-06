import { ComponentFixture, TestBed } from '@angular/core/testing';
import { ActivatedRoute, convertToParamMap, Router } from '@angular/router';
import { Subject } from 'rxjs';

import { PluginLoginOrganizations } from '../../models/plugin-login.model';
import { PluginLoginApiService } from '../../services/plugin-login-api.service';
import { PluginLoginNavigationService } from '../../services/plugin-login-navigation.service';
import { PluginOrgChooserPageComponent } from './plugin-org-chooser-page.component';

// jsdom has no ResizeObserver; app-button's overflow directive only needs it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

const BASE = `/api/auth/plugin-authorize/?plugin=weather&state=${'S'.repeat(43)}`;
const PLUGIN = { identifier: 'weather', name: 'Weather', icon_url: '/api/plugin-public/weather/icon/?v=0.3.0' };

describe('PluginOrgChooserPageComponent', () => {
    const navigation = { continueTo: vi.fn() };
    const router = { navigateByUrl: vi.fn() };
    let responses: Subject<PluginLoginOrganizations>[];
    const api = {
        loginOrganizations: vi.fn(() => {
            const response = new Subject<PluginLoginOrganizations>();
            responses.push(response);
            return response;
        }),
    };

    afterEach(() => vi.unstubAllGlobals());

    beforeEach(() => {
        vi.clearAllMocks();
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        responses = [];
    });

    function render(continueParameter: string | null): ComponentFixture<PluginOrgChooserPageComponent> {
        TestBed.configureTestingModule({
            imports: [PluginOrgChooserPageComponent],
            providers: [
                { provide: PluginLoginNavigationService, useValue: navigation },
                { provide: PluginLoginApiService, useValue: api },
                { provide: Router, useValue: router },
                {
                    provide: ActivatedRoute,
                    useValue: {
                        snapshot: {
                            queryParamMap: convertToParamMap(
                                continueParameter === null ? {} : { continue: continueParameter }
                            ),
                        },
                    },
                },
            ],
        });
        const fixture = TestBed.createComponent(PluginOrgChooserPageComponent);
        fixture.detectChanges();
        return fixture;
    }

    function answer(fixture: ComponentFixture<PluginOrgChooserPageComponent>, body: PluginLoginOrganizations): void {
        responses[0].next(body);
        responses[0].complete();
        fixture.detectChanges();
    }

    function organizationButtons(fixture: ComponentFixture<PluginOrgChooserPageComponent>): HTMLElement[] {
        return Array.from((fixture.nativeElement as HTMLElement).querySelectorAll('.chooser__organization'));
    }

    it('loads the plugin’s login organizations and continues with org set to the picked one', () => {
        const fixture = render(BASE);
        expect(api.loginOrganizations).toHaveBeenCalledExactlyOnceWith('weather');
        answer(fixture, {
            plugin: PLUGIN,
            organizations: [
                { id: 3, name: 'Acme' },
                { id: 5, name: 'Cobalt' },
            ],
        });

        organizationButtons(fixture)[1].click();

        expect(navigation.continueTo).toHaveBeenCalledExactlyOnceWith(`${BASE}&org=5`);
    });

    it('goes to EpicStaff’s start page in-app for a continue that is not EpicStaff’s authorize request, and loads nothing', () => {
        render(`//evil.example${BASE}`);

        expect(router.navigateByUrl).toHaveBeenCalledExactlyOnceWith('/', { replaceUrl: true });
        expect(api.loginOrganizations).not.toHaveBeenCalled();
        expect(navigation.continueTo).not.toHaveBeenCalled();
    });
});
