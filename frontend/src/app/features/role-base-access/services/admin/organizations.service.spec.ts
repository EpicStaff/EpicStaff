import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { GetOrganizationResponse, OrganizationDeleteReport } from '@shared/models';
import { firstValueFrom } from 'rxjs';

import { ConfigService } from '../../../../services/config';
import { OrganizationModelPolicy } from '../../models/model-policy.model';
import { AdminOrganizationsService } from './organizations.service';

const LIST_URL = '/api/admin/organizations/';
const REPORT: OrganizationDeleteReport = { organization_id: 7, affected_resources: {} };

function organization(id: number): GetOrganizationResponse {
    return {
        id,
        name: `Org ${id}`,
        is_active: true,
        member_count: 1,
        admins: [],
        created_at: '2026-01-01T00:00:00Z',
        updated_at: '2026-01-01T00:00:00Z',
    };
}

describe('AdminOrganizationsService', () => {
    let service: AdminOrganizationsService;
    let httpMock: HttpTestingController;

    beforeEach(() => {
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: '/api/' } as unknown as ConfigService },
            ],
        });
        service = TestBed.inject(AdminOrganizationsService);
        httpMock = TestBed.inject(HttpTestingController);
    });

    afterEach(() => httpMock.verify());

    it('previews a deletion without a phrase and deletes only with the verification phrase', () => {
        service.deleteOrganization(7, true).subscribe();
        const preview = httpMock.expectOne('/api/admin/organizations/7/?dry_run=true');
        expect(preview.request.method).toBe('DELETE');
        expect(preview.request.body).toBeNull();
        preview.flush(REPORT);

        service.deleteOrganization(7, false, 'delete-Acme').subscribe();
        const deletion = httpMock.expectOne('/api/admin/organizations/7/?dry_run=false');
        expect(deletion.request.method).toBe('DELETE');
        expect(deletion.request.body).toEqual({ verification_phrase: 'delete-Acme' });
        deletion.flush(REPORT);
    });

    it('lists every organization by following the pages until the last one', async () => {
        const all = firstValueFrom(service.listAll());

        httpMock.expectOne(`${LIST_URL}?page=1&page_size=200`).flush({
            count: 3,
            next: `${LIST_URL}?page=2&page_size=200`,
            previous: null,
            results: [organization(1), organization(2)],
        });
        httpMock.expectOne(`${LIST_URL}?page=2&page_size=200`).flush({
            count: 3,
            next: null,
            previous: `${LIST_URL}?page=1&page_size=200`,
            results: [organization(3)],
        });

        expect((await all).map((listed) => listed.id)).toEqual([1, 2, 3]);
    });
});

describe('AdminOrganizationsService model policy', () => {
    const POLICY_URL = '/api/admin/organizations/7/model-policy/';
    const SYSTEM_ONE_POLICY = { enabled_decision_models: null, system_one_llm_allowed: true };
    const CATALOG_COUNTS = { llm: 3005, embedding: 40, decision: 12 };
    const POLICY: OrganizationModelPolicy = {
        enabled_llm_models: null,
        enabled_embedding_models: [],
        custom_models_allowed: true,
        ...SYSTEM_ONE_POLICY,
        catalog_counts: CATALOG_COUNTS,
        updated_at: null,
        updated_by: null,
    };
    let service: AdminOrganizationsService;
    let httpMock: HttpTestingController;

    beforeEach(() => {
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: '/api/' } as unknown as ConfigService },
            ],
        });
        service = TestBed.inject(AdminOrganizationsService);
        httpMock = TestBed.inject(HttpTestingController);
    });

    afterEach(() => httpMock.verify());

    it('reads the policy of the organization', async () => {
        const policy = firstValueFrom(service.getModelPolicy(7));

        const request = httpMock.expectOne(POLICY_URL);
        expect(request.request.method).toBe('GET');
        request.flush(POLICY);

        expect(await policy).toEqual(POLICY);
    });

    it('sends only the changed fields', () => {
        service.updateModelPolicy(7, { custom_models_allowed: false }).subscribe();

        const request = httpMock.expectOne(POLICY_URL);
        expect(request.request.method).toBe('PATCH');
        expect(request.request.body).toEqual({ custom_models_allowed: false });
        request.flush({ ...POLICY, custom_models_allowed: false });
    });

    it('asks for the catalog models of one kind', async () => {
        const providers = firstValueFrom(service.getModelPolicyModels(7, 'embedding'));

        const request = httpMock.expectOne(`${POLICY_URL}models/?kind=embedding`);
        expect(request.request.method).toBe('GET');
        request.flush([{ provider: 'openai', label: 'OpenAI', models: ['text-embedding-3-small'] }]);

        expect((await providers).map((provider) => provider.models)).toEqual([['text-embedding-3-small']]);
    });
});
