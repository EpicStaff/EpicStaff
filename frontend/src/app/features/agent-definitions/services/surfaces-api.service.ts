import { HttpClient, HttpContext, HttpHeaders, HttpParams } from '@angular/common/http';
import { inject, Injectable } from '@angular/core';
import { ActionCode, LLMProvider, ResourceCode } from '@shared/models';
import { map, Observable } from 'rxjs';

import { withPermission } from '../../../core/http/permission-context';
import { ApiGetRequest } from '../../../core/models/api-request.model';
import { ConfigService } from '../../../services/config';
import { CombinedSurface, CreateSurfaceRequest, PartialUpdateSurfaceRequest, Surface } from '../models/surface.model';
import { SurfaceUsage, SurfaceUsageDto, toSurfaceUsage } from '../models/surface-usage.model';

@Injectable({ providedIn: 'root' })
export class SurfacesApiService {
    private readonly http: HttpClient = inject(HttpClient);
    private readonly configService: ConfigService = inject(ConfigService);

    private readonly httpHeaders = new HttpHeaders({ 'Content-Type': 'application/json' });

    private get baseUrl(): string {
        return `${this.configService.apiUrl}surfaces/`;
    }

    getSurfaces(): Observable<Surface[]> {
        const params = new HttpParams().set('limit', '1000');
        return this.http
            .get<ApiGetRequest<Surface>>(this.baseUrl, {
                params,
                context: withPermission<ApiGetRequest<LLMProvider>>(ResourceCode.Surfaces, ActionCode.Read, {
                    count: 0,
                    next: null,
                    previous: null,
                    results: [],
                }),
            })
            .pipe(map((res) => res.results));
    }

    getById(id: number): Observable<Surface> {
        return this.http.get<Surface>(`${this.baseUrl}${id}/`, { headers: this.httpHeaders });
    }

    getUsage(id: number): Observable<SurfaceUsage> {
        return this.http
            .get<SurfaceUsageDto>(`${this.baseUrl}${id}/usage/`, { headers: this.httpHeaders })
            .pipe(map(toSurfaceUsage));
    }

    create(body: CreateSurfaceRequest, context?: HttpContext): Observable<Surface> {
        return this.http.post<Surface>(this.baseUrl, body, { headers: this.httpHeaders, context });
    }

    partialUpdate(id: number, body: PartialUpdateSurfaceRequest, context?: HttpContext): Observable<Surface> {
        return this.http.patch<Surface>(`${this.baseUrl}${id}/`, body, { headers: this.httpHeaders, context });
    }

    delete(id: number): Observable<void> {
        return this.http.delete<void>(`${this.baseUrl}${id}/`, { headers: this.httpHeaders });
    }

    combine(surfaceIds: number[]): Observable<CombinedSurface> {
        return this.http.post<CombinedSurface>(
            `${this.baseUrl}combine/`,
            { surface_ids: surfaceIds },
            { headers: this.httpHeaders }
        );
    }
}
