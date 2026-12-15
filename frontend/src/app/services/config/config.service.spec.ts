import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { computed } from '@angular/core';
import { TestBed } from '@angular/core/testing';

import { environment } from '../../../environments/environment';
import { ConfigService } from './config.service';

describe('ConfigService', () => {
    it('lets a computed made before the config loaded see the loaded config', async () => {
        const service = TestBed.inject(ConfigService);
        const config = computed(() => service.getConfig());
        expect(config()).toBeNull();

        await service.loadConfig();

        expect(config()).not.toBeNull();
    });

    describe('reading the deployed config.json', () => {
        let wasProduction: boolean;

        // Only a production build reads config.json; the others take the environment file.
        beforeEach(() => {
            wasProduction = environment.production;
            environment.production = true;
            TestBed.configureTestingModule({ providers: [provideHttpClient(), provideHttpClientTesting()] });
        });

        afterEach(() => {
            environment.production = wasProduction;
        });

        it.each([
            ['switched on', { isRealtimeEnabled: true }, true],
            ['missing', {}, false],
        ])('turns voice on only when config.json switches it on: %s', async (_case, realtimeSwitch, expected) => {
            const service = TestBed.inject(ConfigService);

            const loaded = service.loadConfig();
            TestBed.inject(HttpTestingController)
                .expectOne('/config.json')
                .flush({ type: 'docker', apiUrl: '/api/', ...realtimeSwitch });
            await loaded;

            expect(service.isRealtimeEnabled).toBe(expected);
        });
    });
});
