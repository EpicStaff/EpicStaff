import { HttpClient, HttpParams } from '@angular/common/http';
import { inject, Injectable } from '@angular/core';
import { EntityKind, EntityRoleAccessRow } from '@shared/models';
import { Observable } from 'rxjs';

import { ConfigService } from '../../../services/config';

const ITEM_ENDPOINT_OF_KIND: Record<Exclude<EntityKind, 'file'>, string> = {
    flow: 'graphs/',
    agent: 'agent-definitions/',
    python_tool: 'python-code-tool/',
    mcp_tool: 'mcp-tools/',
    knowledge_source: 'source-collections/',
    secret: 'secrets/',
};

/**
 * "Who has access" to one item: every role with its actions on it and why. Needs View on the item and Read on
 * roles; without Roles Read the backend answers a plain 403, so check that type permission before calling.
 */
@Injectable({ providedIn: 'root' })
export class EntityRoleAccessApiService {
    private readonly http = inject(HttpClient);
    private readonly configService = inject(ConfigService);

    /** GET <kind>/{id}/role-access/; a file or folder is named by its path: GET storage/role-access/?path=… */
    getRoleAccess(kind: 'file', path: string): Observable<EntityRoleAccessRow[]>;
    getRoleAccess(kind: Exclude<EntityKind, 'file'>, id: number): Observable<EntityRoleAccessRow[]>;
    getRoleAccess(kind: EntityKind, idOrPath: number | string): Observable<EntityRoleAccessRow[]> {
        const apiUrl = this.configService.apiUrl;
        if (kind === 'file') {
            return this.http.get<EntityRoleAccessRow[]>(`${apiUrl}storage/role-access/`, {
                params: new HttpParams().set('path', String(idOrPath)),
            });
        }
        return this.http.get<EntityRoleAccessRow[]>(`${apiUrl}${ITEM_ENDPOINT_OF_KIND[kind]}${idOrPath}/role-access/`);
    }
}
