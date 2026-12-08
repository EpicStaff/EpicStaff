import { DOCUMENT } from '@angular/common';
import { TestBed } from '@angular/core/testing';

import { PluginLoginNavigationService } from './plugin-login-navigation.service';

describe('PluginLoginNavigationService', () => {
    const location = { origin: 'http://epicstaff.localhost', replace: vi.fn(), assign: vi.fn() };

    function service(): PluginLoginNavigationService {
        TestBed.configureTestingModule({ providers: [{ provide: DOCUMENT, useValue: { location } }] });
        return TestBed.inject(PluginLoginNavigationService);
    }

    it('replaces the page with a path on its own origin, and goes nowhere for one that would leave it', () => {
        const navigation = service();

        navigation.continueTo('//evil.example/api/auth/plugin-authorize/?plugin=weather');
        navigation.continueTo('/api/auth/plugin-authorize/?plugin=weather&org=3');

        expect(location.replace).toHaveBeenCalledExactlyOnceWith(
            'http://epicstaff.localhost/api/auth/plugin-authorize/?plugin=weather&org=3'
        );
        expect(location.assign).not.toHaveBeenCalled();
    });
});
