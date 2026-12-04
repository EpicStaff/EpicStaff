import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { FormControl, FormGroup } from '@angular/forms';
import { AgentSearchConfigs, KnowledgeDefaults, SuggestResponse } from '@shared/models';
import { RAG_SUGGEST_API } from '@shared/services';
import { of } from 'rxjs';

import { ProfileService } from '../../../services/auth/profile.service';
import { API_URL, memberOf, ORGANIZATION_A, PROFILE_URL } from '../../../services/auth/testing/current-user-fixtures';
import { ConfigService } from '../../../services/config';
import { RagTabComponent } from './rag-tab.component';

const CONTEXT_WINDOW = 8000;
const SAFE_BUDGET = 6000;

const SUGGEST_RESPONSE: SuggestResponse = {
    metrics: { total_documents: 1, total_chunks: 1, avg_chunk_size: 1 } as SuggestResponse['metrics'],
    resolved_llm_name: null,
    llm_resolution_warning: null,
    effective_llm_context_window: CONTEXT_WINDOW,
    safe_token_budget: SAFE_BUDGET,
    clamped_fields: [],
    suggested_params: {},
};

/** Signs in a member of org A whose knowledge settings are changed by `knowledge`. */
function signIn(knowledge: Partial<KnowledgeDefaults>): void {
    TestBed.configureTestingModule({
        providers: [
            provideHttpClient(),
            provideHttpClientTesting(),
            { provide: ConfigService, useValue: { apiUrl: API_URL } },
            {
                provide: RAG_SUGGEST_API,
                useValue: {
                    suggestGraphSearchParams: () => of(SUGGEST_RESPONSE),
                    suggestNaiveSearchParams: () => of(SUGGEST_RESPONSE),
                },
            },
        ],
    });
    TestBed.overrideComponent(RagTabComponent, { set: { template: '', imports: [] } });
    const user = memberOf(ORGANIZATION_A);
    TestBed.inject(ProfileService).getCurrentUser().subscribe();
    TestBed.inject(HttpTestingController)
        .expectOne(PROFILE_URL)
        .flush({
            ...user,
            preferences: { ...user.preferences, knowledge: { ...user.preferences.knowledge, ...knowledge } },
        });
}

function render(
    rag: { rag_id: number | null; rag_type: string },
    searchConfigs: AgentSearchConfigs | null = null
): { component: RagTabComponent; form: FormGroup } {
    const fixture = TestBed.createComponent(RagTabComponent);
    const form = new FormGroup({
        knowledge_collection: new FormControl(7),
        rag: new FormControl(rag),
    });
    fixture.componentRef.setInput('form', form);
    fixture.componentRef.setInput('allKnowledgeSources', []);
    fixture.componentRef.setInput('agentRags', []);
    fixture.componentRef.setInput('searchConfigs', searchConfigs);
    fixture.detectChanges();
    return { component: fixture.componentInstance, form };
}

describe('RagTabComponent validation', () => {
    it('blocks proportions summing above 1, but only warns on token values above the model limits', () => {
        signIn({});
        const { component } = render({ rag_id: null, rag_type: 'graph' });
        const local = component.localGroup!;
        const drift = component.driftGroup!;

        local.patchValue({ text_unit_prop: 0.6, community_prop: 0.5 });
        drift.patchValue({ local_search_text_unit_prop: 0.6, local_search_community_prop: 0.5 });
        expect(local.hasError('proportionSum')).toBe(true);
        expect(drift.hasError('proportionSum')).toBe(true);

        // Float noise at exactly 1 must not block the save.
        local.patchValue({ text_unit_prop: 0.7, community_prop: 0.3 });
        expect(local.hasError('proportionSum')).toBe(false);

        const maxContextTokens = component.basicGroup!.get('max_context_tokens')!;
        maxContextTokens.setValue(CONTEXT_WINDOW + 1);
        expect(maxContextTokens.valid).toBe(true);
        expect(component.tokenWarning().max).toBe(SAFE_BUDGET);

        drift.patchValue({ data_max_tokens: 4000, reduce_max_tokens: 5000 });
        expect(drift.get('reduce_max_tokens')!.valid).toBe(true);
        expect(component.driftTokenCapWarning.max).toBe(4000);
    });
});

describe('RagTabComponent naive search settings', () => {
    it.each([
        {
            case: 'the app defaults with no config and nothing of mine',
            knowledge: {},
            searchConfigs: null,
            saved: { search_limit: 3, similarity_threshold: 0.2 },
        },
        {
            case: 'mine with no config',
            knowledge: { search_limit: 10, similarity_threshold: 0.35 },
            searchConfigs: null,
            saved: { search_limit: 10, similarity_threshold: 0.35 },
        },
        {
            case: 'the stored config over mine',
            knowledge: { search_limit: 10, similarity_threshold: 0.35 },
            searchConfigs: { naive: { search_limit: 5, similarity_threshold: 0.5 } },
            saved: { search_limit: 5, similarity_threshold: 0.5 },
        },
    ] satisfies {
        case: string;
        knowledge: Partial<KnowledgeDefaults>;
        searchConfigs: AgentSearchConfigs | null;
        saved: object;
    }[])('opens with $case', ({ knowledge, searchConfigs, saved }) => {
        signIn(knowledge);

        const { form } = render({ rag_id: 3, rag_type: 'naive' }, searchConfigs);

        expect(form.get('search_configs')!.value).toEqual({ ...saved, is_suggested: false });
    });
});
