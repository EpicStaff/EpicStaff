import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { GetMeResponse } from '@shared/models';

import { ProfileService } from '../../../services/auth/profile.service';
import { ConfigService } from '../../../services/config';
import { ProfileTourProgressStore } from './profile-tour-progress-store.service';

function profileOf(userId: number, completedTours: readonly string[]): GetMeResponse {
    return {
        id: userId,
        email: `user${userId}@example.com`,
        is_superadmin: false,
        memberships: [],
        completed_tours: [...completedTours],
    } as unknown as GetMeResponse;
}

describe('ProfileTourProgressStore', () => {
    let backend: HttpTestingController;
    let profileService: ProfileService;
    let store: ProfileTourProgressStore;

    beforeEach(() => {
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: '/api/' } as unknown as ConfigService },
            ],
        });
        backend = TestBed.inject(HttpTestingController);
        profileService = TestBed.inject(ProfileService);
        store = TestBed.inject(ProfileTourProgressStore);
    });

    afterEach(() => backend.verify());

    function signIn(userId: number, completedTours: readonly string[]): void {
        profileService.getCurrentUser().subscribe();
        backend.expectOne({ method: 'GET', url: '/api/profile/' }).flush(profileOf(userId, completedTours));
    }

    it('saves a completion to the profile and reports the tours the backend returns', () => {
        signIn(7, ['quick-start']);
        const saved = vi.fn();

        store.markCompleted('release-notes').subscribe(saved);
        const save = backend.expectOne({ method: 'POST', url: '/api/profile/tours/release-notes/complete/' });
        expect(save.request.body).toBeNull();
        expect([...store.completedTourKeys()]).toEqual(['quick-start']);
        save.flush(profileOf(7, ['quick-start', 'release-notes']));

        expect(saved).toHaveBeenCalledTimes(1);
        expect(store.userId()).toBe(7);
        expect([...store.completedTourKeys()].sort()).toEqual(['quick-start', 'release-notes']);
    });

    it('keeps the tours of another user who signed in while a save was on its way', () => {
        signIn(7, []);
        store.markCompleted('release-notes').subscribe();
        const save = backend.expectOne({ method: 'POST', url: '/api/profile/tours/release-notes/complete/' });

        profileService.clearCurrentUser();
        signIn(8, ['quick-start']);
        save.flush(profileOf(7, ['release-notes']));

        expect(store.userId()).toBe(8);
        expect([...store.completedTourKeys()]).toEqual(['quick-start']);
    });

    it('fails, and leaves the tour not completed, when the backend refuses the save (tour limit reached)', () => {
        signIn(7, []);
        const failed = vi.fn();

        store.markCompleted('release-notes').subscribe({ error: failed });
        backend.expectOne({ method: 'POST', url: '/api/profile/tours/release-notes/complete/' }).flush(
            {
                type: 'client_error',
                errors: [
                    {
                        code: 'tour_limit_exceeded',
                        detail: 'Maximum number of completed tours reached (50).',
                        attr: null,
                        context: null,
                    },
                ],
            },
            { status: 400, statusText: 'Bad Request' }
        );

        expect(failed).toHaveBeenCalledTimes(1);
        expect([...store.completedTourKeys()]).toEqual([]);
    });
});
