import { provideHttpClient } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';

import { APP_TOURS } from './app.tours';
import type { TourDefinition } from './core/guided-tour';
import { TOUR_PROGRESS_STORE } from './core/guided-tour';
import { validateTourDefinitions } from './core/guided-tour/registry/validate-tour-definitions';

describe('APP_TOURS', () => {
    /** Built as the registry builds them: in an injection context, with the app's root services. */
    function buildAppTours(): TourDefinition[] {
        return APP_TOURS.map((createTour) => TestBed.runInInjectionContext(createTour));
    }

    beforeEach(() => {
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                {
                    // Tours gated on earlier tours (Agent, Flow, Knowledge are gated on Quick Start) read this store
                    // in their `isAvailable`. A minimal stub keeps the validator from caring about who is signed in.
                    provide: TOUR_PROGRESS_STORE,
                    useValue: {
                        userId: signal<number | null>(null),
                        completedTourKeys: signal<ReadonlySet<string>>(new Set()),
                        signIn: () => undefined,
                        signOut: () => undefined,
                        markCompleted: () => {
                            throw new Error('not used in this test');
                        },
                    },
                },
            ],
        });
    });

    it('holds only valid tours, under distinct keys', () => {
        expect(validateTourDefinitions(buildAppTours()).problems).toEqual([]);
    });
});
