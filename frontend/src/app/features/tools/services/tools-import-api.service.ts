import { HttpClient } from '@angular/common/http';
import { inject, Injectable } from '@angular/core';
import { Observable } from 'rxjs';

import { InspectResult } from '../../../core/models/review-item.model';
import { ConfigService } from '../../../services/config';

/** Imports an export file of Python tools, MCP tools or both. */
@Injectable({ providedIn: 'root' })
export class ToolsImportApiService {
    private readonly http = inject(HttpClient);
    private readonly configService = inject(ConfigService);

    private get baseUrl(): string {
        return `${this.configService.apiUrl}tools/import/`;
    }

    importTools(file: File, importLabels = true): Observable<Record<string, unknown>> {
        const form = new FormData();
        form.append('file', file);
        form.append('import_labels', String(importLabels));
        return this.http.post<Record<string, unknown>>(this.baseUrl, form);
    }

    inspectImport(file: File): Observable<InspectResult> {
        const form = new FormData();
        form.append('file', file);
        return this.http.post<InspectResult>(`${this.baseUrl}inspect/`, form);
    }
}
