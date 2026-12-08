import { HttpClient } from '@angular/common/http';
import { inject, Injectable } from '@angular/core';
import { Observable } from 'rxjs';

import { ConfigService } from '../../../services/config';
import { OrganizationSpend, OrganizationSpendUpdate } from '../models/organization-spend.model';

@Injectable({
    providedIn: 'root',
})
export class OrganizationSpendApiService {
    private readonly configService = inject(ConfigService);
    private readonly http = inject(HttpClient);

    private get url(): string {
        return this.configService.apiUrl + 'admin/organizations/spend/';
    }

    get(): Observable<OrganizationSpend> {
        return this.http.get<OrganizationSpend>(this.url);
    }

    update(data: OrganizationSpendUpdate): Observable<OrganizationSpend> {
        return this.http.patch<OrganizationSpend>(this.url, data);
    }
}
