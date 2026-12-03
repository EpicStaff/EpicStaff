import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';

import { ProfileService } from './auth/profile.service';
import { API_URL, memberOf, ORGANIZATION_A, PROFILE_URL } from './auth/testing/current-user-fixtures';
import { ConfigService } from './config';
import { ListSortMemoryService } from './list-sort-memory.service';

const SORTS = ['default', 'name_asc', 'name_desc'] as const;

describe('ListSortMemoryService', () => {
    let memory: ListSortMemoryService;
    let http: HttpTestingController;

    beforeEach(() => {
        localStorage.clear();
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: API_URL } },
            ],
        });
        memory = TestBed.inject(ListSortMemoryService);
        http = TestBed.inject(HttpTestingController);
    });

    afterEach(() => localStorage.clear());

    function signInAs(userId: number): void {
        const profile = TestBed.inject(ProfileService);
        profile.clearCurrentUser();
        profile.getCurrentUser().subscribe();
        http.expectOne(PROFILE_URL).flush({ ...memberOf(ORGANIZATION_A), id: userId });
    }

    it('gives a user back their own sort, not the one another user chose in this browser', () => {
        signInAs(1);
        memory.write('flows', 'name_desc');

        signInAs(2);
        expect(memory.read('flows', SORTS)).toBeNull();
        memory.write('flows', 'name_asc');

        signInAs(1);
        expect(memory.read('flows', SORTS)).toBe('name_desc');
    });

    it('keeps each list its own sort', () => {
        signInAs(1);
        memory.write('flows', 'name_desc');

        expect(memory.read('tools', SORTS)).toBeNull();
    });

    it('ignores a stored sort the list no longer offers', () => {
        signInAs(1);
        memory.write('flows', 'most_used');

        expect(memory.read('flows', SORTS)).toBeNull();
    });
});
