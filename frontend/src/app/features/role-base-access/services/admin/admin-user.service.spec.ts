import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { UserDeleteReport } from '@shared/models';

import { ConfigService } from '../../../../services/config';
import { AdminUserService } from './admin-user.service';

const REPORT: UserDeleteReport = { user_id: 42, affected_resources: {} };

describe('AdminUserService.deleteUser', () => {
    let service: AdminUserService;
    let httpMock: HttpTestingController;

    beforeEach(() => {
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: '/api/' } as unknown as ConfigService },
            ],
        });
        service = TestBed.inject(AdminUserService);
        httpMock = TestBed.inject(HttpTestingController);
    });

    afterEach(() => httpMock.verify());

    it('sends a dry run without a body and a real delete with the verification phrase', () => {
        service.deleteUser(42, true).subscribe();
        service.deleteUser(42, false, 'delete-jane@example.com').subscribe();

        const dryRun = httpMock.expectOne('/api/admin/users/42/?dry_run=true');
        const realDelete = httpMock.expectOne('/api/admin/users/42/?dry_run=false');
        expect([dryRun.request.method, realDelete.request.method]).toEqual(['DELETE', 'DELETE']);
        expect(dryRun.request.body).toBeNull();
        expect(realDelete.request.body).toEqual({ verification_phrase: 'delete-jane@example.com' });
        dryRun.flush(REPORT);
        realDelete.flush(REPORT);
    });
});
