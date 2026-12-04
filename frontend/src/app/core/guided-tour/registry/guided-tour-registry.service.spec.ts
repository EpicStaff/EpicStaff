import { EnvironmentInjector } from '@angular/core';
import { TestBed } from '@angular/core/testing';

import { TourDefinition, TourStep } from '../model/tour-definition';
import { GuidedTourRegistry } from './guided-tour-registry.service';
import { provideGuidedTours } from './provide-guided-tours';

function step(id: string): TourStep {
    return { id, content: { title: id, body: [] } };
}

function tour(key: string, steps: TourStep[] = [step('only')]): TourDefinition {
    return { key, label: key, icon: 'help', autoStart: 'manual', isAvailable: () => true, steps };
}

describe('GuidedTourRegistry', () => {
    it('in production, keeps only the valid tours, the first under each key, and logs the problems', () => {
        const consoleError = vi.spyOn(console, 'error').mockImplementation(() => undefined);
        TestBed.configureTestingModule({
            providers: [
                provideGuidedTours(
                    () => tour('first'),
                    () => tour('invalid', []),
                    () => tour('first', [step('other')]),
                    () => {
                        throw new Error('The tour factory failed');
                    },
                    () => tour('last')
                ),
            ],
        });

        vi.stubGlobal('ngDevMode', false);
        const registry = TestBed.inject(GuidedTourRegistry);
        vi.unstubAllGlobals();

        expect(registry.tours.map((registered) => registered.key)).toEqual(['first', 'last']);
        expect(registry.find('first')?.steps[0].id).toBe('only');
        expect(registry.find('invalid')).toBeNull();
        expect(consoleError).toHaveBeenCalled();
        consoleError.mockRestore();
    });

    it('in dev mode (and specs), fails the app start with every problem listed in one error', () => {
        TestBed.configureTestingModule({
            providers: [
                provideGuidedTours(
                    () => tour('Intro', []),
                    () => tour('other', [step('same'), step('same')])
                ),
            ],
        });

        // Starting the app: anything injected creates the environment, which runs its initializers.
        expect(() => TestBed.inject(EnvironmentInjector)).toThrow(
            /Invalid guided tour definitions:[\s\S]*Tour key "Intro" must be[\s\S]*Tour "Intro" has no steps\.[\s\S]*Tour "other" has more than one step "same"\./
        );
    });
});
