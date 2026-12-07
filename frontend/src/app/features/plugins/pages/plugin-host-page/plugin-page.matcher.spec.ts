import { Component } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { RouterTestingHarness } from '@angular/router/testing';

import { pluginPageMatcher } from './plugin-page.matcher';

@Component({ template: '' })
class StubPageComponent {}

@Component({ selector: 'app-fallback-page', template: '' })
class FallbackPageComponent {}

describe('pluginPageMatcher', () => {
    it('routes plugins/<identifier>/… to the plugin page, but never lets matrix params stand in for the identifier', async () => {
        TestBed.configureTestingModule({
            providers: [
                provideRouter([
                    { matcher: pluginPageMatcher, component: StubPageComponent },
                    { path: '**', component: FallbackPageComponent },
                ]),
            ],
        });
        const harness = await RouterTestingHarness.create();

        expect(await harness.navigateByUrl('/plugins/weather/forecast/berlin')).toBeInstanceOf(StubPageComponent);
        for (const url of [
            '/plugins;identifier=chat/weather/forecast',
            '/plugins/weather;identifier=chat/forecast',
            '/plugins/weather/forecast;identifier=chat',
        ]) {
            expect(await harness.navigateByUrl(url), url).toBeInstanceOf(FallbackPageComponent);
        }
    });
});
