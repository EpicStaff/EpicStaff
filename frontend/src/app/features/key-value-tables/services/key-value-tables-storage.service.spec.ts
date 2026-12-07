import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting, TestRequest } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';

import { ConfigService } from '../../../services/config';
import { KeyValueTable } from '../models/key-value-table.model';
import { KeyValueTablesStorageService } from './key-value-tables-storage.service';

const TABLES_URL = '/api/key-value-tables/';

function table(id: number, name: string): KeyValueTable {
    return {
        id,
        name,
        description: '',
        entry_count: 0,
        created_at: '',
        updated_at: '',
        created_by: null,
        last_edited_by: null,
        last_edited_at: null,
    };
}

describe('KeyValueTablesStorageService', () => {
    let service: KeyValueTablesStorageService;
    let httpMock: HttpTestingController;

    beforeEach(() => {
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: '/api/' } as unknown as ConfigService },
            ],
        });
        service = TestBed.inject(KeyValueTablesStorageService);
        httpMock = TestBed.inject(HttpTestingController);
    });

    afterEach(() => httpMock.verify());

    function pendingLoads(): TestRequest[] {
        return httpMock.match((request) => request.url === TABLES_URL);
    }

    function answer(request: TestRequest, tables: KeyValueTable[]): void {
        request.flush({ count: tables.length, next: null, previous: null, results: tables });
    }

    const names = (): string[] => service.tables().map((loaded) => loaded.name);

    it('shares one request between concurrent loads and publishes its tables', () => {
        service.loadTables().subscribe();
        service.loadTables().subscribe();

        const requests = pendingLoads();
        expect(requests).toHaveLength(1);
        answer(requests[0], [table(1, 'Customers')]);

        expect(names()).toEqual(['Customers']);
    });

    it('sends a fresh request for a load after the previous one has answered', () => {
        service.loadTables().subscribe();
        answer(pendingLoads()[0], [table(1, 'Customers')]);

        service.loadTables().subscribe();
        const requests = pendingLoads();
        expect(requests).toHaveLength(1);
        answer(requests[0], [table(1, 'Customers'), table(2, 'Orders')]);

        expect(names()).toEqual(['Customers', 'Orders']);
    });

    it('empties the tables on clear (org switch, logout)', () => {
        service.loadTables().subscribe();
        answer(pendingLoads()[0], [table(1, 'Customers')]);

        service.clear();

        expect(service.tables()).toEqual([]);
    });

    it("drops a late answer from before clear() and keeps the new org's tables", () => {
        service.loadTables().subscribe();
        service.clear();
        service.loadTables().subscribe();

        const [stale, fresh] = pendingLoads();
        answer(fresh, [table(2, 'OrgBCustomers')]);
        answer(stale, [table(1, 'OrgACustomers')]);

        expect(names()).toEqual(['OrgBCustomers']);
    });

    it('drops a late answer from before clear() even when nothing loaded since', () => {
        service.loadTables().subscribe();
        service.clear();

        answer(pendingLoads()[0], [table(1, 'OrgACustomers')]);

        expect(service.tables()).toEqual([]);
    });

    it('keeps the load started after clear() as the one later loads join, once the older one answers', () => {
        service.loadTables().subscribe();
        service.clear();
        service.loadTables().subscribe();
        const [stale, fresh] = pendingLoads();
        answer(stale, []);

        service.loadTables().subscribe();

        expect(pendingLoads()).toHaveLength(0);
        answer(fresh, [table(2, 'OrgBCustomers')]);
        expect(names()).toEqual(['OrgBCustomers']);
    });

    describe('reloadTables (after a create, rename or delete)', () => {
        it('does not join a pending load, and keeps its own answer over the late stale one', () => {
            const reloaded = vi.fn();
            service.loadTables().subscribe();
            service.reloadTables().subscribe(reloaded);

            const [stale, fresh] = pendingLoads();
            answer(fresh, [table(1, 'Customers'), table(2, 'Orders')]);
            expect(reloaded.mock.calls[0][0].map((loaded: KeyValueTable) => loaded.name)).toEqual([
                'Customers',
                'Orders',
            ]);

            answer(stale, [table(1, 'Customers')]);
            expect(names()).toEqual(['Customers', 'Orders']);
        });

        it('stays the load later callers join, even once the superseded load answers', () => {
            service.loadTables().subscribe();
            service.reloadTables().subscribe();
            const [stale, fresh] = pendingLoads();
            answer(stale, [table(1, 'Customers')]);

            service.loadTables().subscribe();

            expect(pendingLoads()).toHaveLength(0);
            answer(fresh, [table(1, 'Customers'), table(2, 'Orders')]);
            expect(names()).toEqual(['Customers', 'Orders']);
        });
    });
});
