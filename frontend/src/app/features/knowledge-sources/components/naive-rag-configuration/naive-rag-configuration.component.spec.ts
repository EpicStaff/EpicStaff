// Pins what "Re-include Files" asks the server for: configs for the files that have none, with the user's chunk
// settings. The table and the chunk preview are left out of the render.
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';

import { ProfileService } from '../../../../services/auth/profile.service';
import {
    API_URL,
    memberOf,
    ORGANIZATION_A,
    PROFILE_URL,
} from '../../../../services/auth/testing/current-user-fixtures';
import { ConfigService } from '../../../../services/config';
import { NaiveRagConfigurationComponent } from './naive-rag-configuration.component';

describe('NaiveRagConfigurationComponent "Re-include Files"', () => {
    it('sends my chunk settings for the files it adds configs for', () => {
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: API_URL } },
            ],
        });
        TestBed.overrideComponent(NaiveRagConfigurationComponent, { set: { template: '', imports: [] } });
        const http = TestBed.inject(HttpTestingController);
        const user = memberOf(ORGANIZATION_A);
        const chunkSettings = { chunk_strategy: 'character', chunk_size: 500, chunk_overlap: 50 } as const;
        TestBed.inject(ProfileService).getCurrentUser().subscribe();
        http.expectOne(PROFILE_URL).flush({
            ...user,
            preferences: { ...user.preferences, knowledge: { ...user.preferences.knowledge, ...chunkSettings } },
        });
        const fixture = TestBed.createComponent(NaiveRagConfigurationComponent);
        fixture.componentRef.setInput('naiveRagId', 7);
        fixture.componentRef.setInput('collectionId', 5);

        fixture.componentInstance.initDocuments();

        const initialize = http.expectOne('/api/naive-rag/7/document-configs/initialize/');
        expect(initialize.request.body).toEqual(chunkSettings);
        initialize.flush({ configs_created: 0 });
        http.verify();
    });
});
