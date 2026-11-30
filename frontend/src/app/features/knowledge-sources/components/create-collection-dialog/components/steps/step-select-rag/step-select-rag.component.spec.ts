import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { EmbeddingConfig, OrgKeyedId } from '@shared/models';

import { ActiveOrgService } from '../../../../../../../services/auth/active-org.service';
import { ProfileService } from '../../../../../../../services/auth/profile.service';
import {
    API_URL,
    memberOf,
    ORGANIZATION_A,
    ORGANIZATION_B,
    PROFILE_URL,
} from '../../../../../../../services/auth/testing/current-user-fixtures';
import { ConfigService } from '../../../../../../../services/config';
import { CreateCollectionDtoResponse } from '../../../../../models/collection.model';
import { StepSelectRagComponent } from './step-select-rag.component';

// jsdom has no ResizeObserver; the embedder select's overflow tooltip only needs it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

function embeddingConfig(id: number, customName: string): EmbeddingConfig {
    return { id, custom_name: customName, model: 1 } as EmbeddingConfig;
}

describe('StepSelectRagComponent embedder', () => {
    let fixture: ComponentFixture<StepSelectRagComponent>;
    let http: HttpTestingController;

    beforeEach(() => {
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: API_URL } },
            ],
        });
        http = TestBed.inject(HttpTestingController);
    });

    afterEach(() => {
        http.verify();
        vi.unstubAllGlobals();
        localStorage.clear();
    });

    /** The step in org A, which has the embedders "Small" (5) and "Large" (6), with my embedders `embedderId`. */
    function render(embedderId: OrgKeyedId, picked: number | null = null): void {
        const user = memberOf(ORGANIZATION_A, ORGANIZATION_B);
        TestBed.inject(ActiveOrgService).set(ORGANIZATION_A.id);
        TestBed.inject(ProfileService).getCurrentUser().subscribe();
        http.expectOne(PROFILE_URL).flush({
            ...user,
            preferences: {
                ...user.preferences,
                knowledge: { ...user.preferences.knowledge, embedder_id: embedderId },
            },
        });
        fixture = TestBed.createComponent(StepSelectRagComponent);
        fixture.componentRef.setInput('collection', { collection_id: 1 } as CreateCollectionDtoResponse);
        fixture.componentRef.setInput('selectedEmbedder', picked);
        fixture.detectChanges();
        http.expectOne((request) => request.url.startsWith('/api/embedding-configs/')).flush({
            count: 2,
            next: null,
            previous: null,
            results: [embeddingConfig(5, 'Small'), embeddingConfig(6, 'Large')],
        });
        http.expectOne((request) => request.url.startsWith('/api/llm-configs/')).flush({
            count: 0,
            next: null,
            previous: null,
            results: [],
        });
        fixture.detectChanges();
    }

    function shownEmbedder(): string | undefined {
        return (fixture.nativeElement as HTMLElement).querySelector('app-select .selector__btn')?.textContent?.trim();
    }

    it.each([
        { case: 'mine in this org', embedderId: { [ORGANIZATION_A.id]: 6 }, picked: null, shown: 'Large' },
        {
            case: 'mine the org no longer has',
            embedderId: { [ORGANIZATION_A.id]: 99 },
            picked: null,
            shown: 'Select option',
        },
        {
            case: 'mine in another org only',
            embedderId: { [ORGANIZATION_B.id]: 6 },
            picked: null,
            shown: 'Select option',
        },
        { case: 'the one already picked', embedderId: { [ORGANIZATION_A.id]: 6 }, picked: 5, shown: 'Small' },
    ])('opens with $case', ({ embedderId, picked, shown }) => {
        render(embedderId, picked);

        expect(shownEmbedder()).toBe(shown);
    });
});
