import { provideHttpClient, withInterceptors } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting, TestRequest } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { ActionCode, ResourceCode } from '@shared/models';
import { Observable } from 'rxjs';

import { preflightPermissionInterceptor } from '../../../core/interceptors/preflight-permission.interceptor';
import { PermissionsService } from '../../../services/auth/permissions.service';
import { ConfigService } from '../../../services/config';
import { CollectionsApiService } from './collections-api.service';
import { GraphRagService } from './graph-rag.service';
import { NaiveRagService } from './naive-rag.service';

type Row = Record<string, number>;

interface KnowledgeList {
    name: string;
    url: string;
    idKey: string;
    load: () => Observable<unknown>;
    /** One page as the server sends it, `total` being the count of all rows. */
    page: (rows: Row[], total: number) => object;
    /** What the service emits for these rows once it has them all. */
    complete: (rows: Row[]) => object;
}

const KNOWLEDGE_LISTS: KnowledgeList[] = [
    {
        name: 'getCollections',
        url: '/api/source-collections/',
        idKey: 'collection_id',
        load: () => TestBed.inject(CollectionsApiService).getCollections(),
        page: (rows, total) => ({ count: total, results: rows }),
        complete: (rows) => rows,
    },
    {
        name: 'getDocumentsByCollectionId',
        url: '/api/source-collections/7/documents/',
        idKey: 'document_id',
        load: () => TestBed.inject(CollectionsApiService).getDocumentsByCollectionId(7),
        page: (rows, total) => ({
            collection_id: 7,
            collection_name: 'Manuals',
            document_count: total,
            documents: rows,
        }),
        complete: (rows) => ({
            collection_id: 7,
            collection_name: 'Manuals',
            document_count: rows.length,
            documents: rows,
        }),
    },
    {
        name: 'getDocumentConfigs',
        url: '/api/naive-rag/7/document-configs/',
        idKey: 'naive_rag_document_id',
        load: () => TestBed.inject(NaiveRagService).getDocumentConfigs(7),
        page: (rows, total) => ({ naive_rag_id: 7, total_configs: total, configs: rows }),
        complete: (rows) => ({ naive_rag_id: 7, total_configs: rows.length, configs: rows }),
    },
    {
        name: 'getRagDocuments',
        url: '/api/graph-rag/7/documents/list/',
        idKey: 'graph_rag_document_id',
        load: () => TestBed.inject(GraphRagService).getRagDocuments(7),
        page: (rows, total) => ({ graph_rag_id: 7, total_documents: total, documents: rows }),
        complete: (rows) => ({ graph_rag_id: 7, total_documents: rows.length, documents: rows }),
    },
];

describe('Knowledge lists load every page', () => {
    let httpMock: HttpTestingController;

    beforeEach(() => {
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(withInterceptors([preflightPermissionInterceptor])),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: '/api/' } },
            ],
        });
        httpMock = TestBed.inject(HttpTestingController);
    });

    function expectPageRequest(url: string, offset: number): TestRequest {
        return httpMock.expectOne((request) => {
            const [path, query] = request.urlWithParams.split('?');
            const params = new URLSearchParams(query);
            return path === url && params.get('limit') === '1000' && Number(params.get('offset') ?? 0) === offset;
        }, `GET ${url} with limit=1000 and offset ${offset}`);
    }

    describe.each(KNOWLEDGE_LISTS)('$name', (list) => {
        function rows(count: number): Row[] {
            return Array.from({ length: count }, (_, index) => ({ [list.idKey]: index + 1 }));
        }

        function flushPage(all: Row[], offset: number): void {
            const link = (target: number) => `http://localhost${list.url}?limit=1000&offset=${target}`;
            expectPageRequest(list.url, offset).flush({
                ...list.page(all.slice(offset, offset + 1000), all.length),
                next: offset + 1000 < all.length ? link(offset + 1000) : null,
                previous: offset > 0 ? link(offset - 1000) : null,
            });
        }

        it('asks once when everything fits in one page', () => {
            const all = rows(2);
            const emitted: unknown[] = [];
            list.load().subscribe((value) => emitted.push(value));

            flushPage(all, 0);

            expect(emitted).toHaveLength(1);
            expect(emitted[0]).toMatchObject(list.complete(all));
            httpMock.verify();
        });

        it('emits the rows of all pages once, in order', () => {
            const all = rows(2001);
            const emitted: unknown[] = [];
            list.load().subscribe((value) => emitted.push(value));

            flushPage(all, 0);
            flushPage(all, 1000);
            flushPage(all, 2000);

            expect(emitted).toHaveLength(1);
            expect(emitted[0]).toMatchObject(list.complete(all));
            httpMock.verify();
        });
    });

    it('emits no collections, without a request, when the user may not read knowledge', () => {
        TestBed.inject(PermissionsService).setActivePermissions({
            org_id: 1,
            is_superadmin: false,
            role: { id: 1, name: 'Custom' },
            permissions: { [ResourceCode.Flows]: [ActionCode.Read] } as Record<ResourceCode, ActionCode[]>,
        });
        const emitted: unknown[] = [];

        TestBed.inject(CollectionsApiService)
            .getCollections()
            .subscribe((collections) => emitted.push(collections));

        expect(emitted).toEqual([[]]);
        httpMock.verify();
    });
});
