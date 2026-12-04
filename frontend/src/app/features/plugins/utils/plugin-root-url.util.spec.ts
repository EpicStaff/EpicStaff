import { TestBed } from '@angular/core/testing';
import { Router } from '@angular/router';

import { OrgSwitchNavigationService } from '../../../core/services/org-switch-navigation.service';
import { providePluginsExtensions } from '../plugins.providers';
import { pluginRootUrl } from './plugin-root-url.util';

describe('pluginRootUrl', () => {
    it.each([
        ['/plugins/weather', '/plugins/weather'],
        ['/plugins/weather/forecast/berlin?days=3#top', '/plugins/weather'],
        ['/plugins/weather?city=Rome', '/plugins/weather'],
        ['/plugins/weather;x=1/forecast', '/plugins/weather'],
    ])('keeps only the plugin of %s', (url, root) => {
        expect(pluginRootUrl(url)).toBe(root);
    });

    it.each(['/plugins', '/plugins/', '/pluginsx/weather', '/workspace/plugins/weather', '/flows/12'])(
        'leaves %s to the other rules',
        (url) => {
            expect(pluginRootUrl(url)).toBeNull();
        }
    );

    it('sends an organization switch on a plugin page to the plugin root', async () => {
        const navigateByUrl = vi.fn().mockResolvedValue(true);
        TestBed.configureTestingModule({
            providers: [
                providePluginsExtensions(),
                { provide: Router, useValue: { url: '/plugins/weather/forecast?city=Rome', navigateByUrl } },
            ],
        });

        TestBed.inject(OrgSwitchNavigationService).reenterAfterOrgSwitch();

        await vi.waitFor(() => expect(navigateByUrl).toHaveBeenLastCalledWith('/plugins/weather'));
    });
});
