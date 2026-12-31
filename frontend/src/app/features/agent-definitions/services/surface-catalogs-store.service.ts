import { DestroyRef, effect, inject, Injectable, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { EMPTY, Observable, of } from 'rxjs';
import { expand, finalize, map, reduce, shareReplay, tap } from 'rxjs/operators';

import { StorageTreeNode } from '../../files/models/storage.models';
import { StorageApiService } from '../../files/services/storage-api.service';
import { CollectionsApiService } from '../../knowledge-sources/services/collections-api.service';
import { TOOL_LIST_MAX_LIMIT, ToolListQuery, ToolListRow } from '../../tools/models/tool-list.model';
import { ToolListApiService } from '../../tools/services/tool-list-api.service';
import { SurfaceCollectionOption, SurfaceToolOption, toolSettingVariables } from '../models/surface-card.model';

export interface StorageFileMeta {
    name: string;
    path: string;
    type: 'file' | 'folder';
}

function indexStorageNodes(
    nodes: readonly StorageTreeNode[],
    meta: Map<number, StorageFileMeta>,
    folderIdByPath: Map<string, number>
): void {
    for (const node of nodes) {
        if (node.id != null) {
            meta.set(node.id, { name: node.name, path: node.path, type: node.type });
            if (node.type === 'folder') folderIdByPath.set(node.path.replace(/\/+$/, ''), node.id);
        }
        if (node.type === 'folder') indexStorageNodes(node.children ?? [], meta, folderIdByPath);
    }
}

/** No filter, default sort: every tool for the surface cards' picker. */
const ALL_TOOLS: ToolListQuery = { search: '', type: [], usage: [], labels: [], unlabeled: false, sort: 'default' };

@Injectable()
export class SurfaceCatalogsStore {
    private readonly toolList = inject(ToolListApiService);
    private readonly collectionsService = inject(CollectionsApiService);
    private readonly storageApi = inject(StorageApiService);
    private readonly destroyRef = inject(DestroyRef);

    private readonly pythonSignal = signal<SurfaceToolOption[]>([]);
    private readonly mcpSignal = signal<SurfaceToolOption[]>([]);
    private readonly collectionsSignal = signal<SurfaceCollectionOption[]>([]);
    private readonly storageTreeSignal = signal<StorageTreeNode[]>([]);
    private readonly storageFileMetaSignal = signal<ReadonlyMap<number, StorageFileMeta>>(new Map());
    private readonly folderIdByPathSignal = signal<ReadonlyMap<string, number>>(new Map());

    readonly pythonTools = this.pythonSignal.asReadonly();
    readonly mcpTools = this.mcpSignal.asReadonly();
    readonly collections = this.collectionsSignal.asReadonly();
    readonly storageTree = this.storageTreeSignal.asReadonly();
    readonly storageFileMeta = this.storageFileMetaSignal.asReadonly();

    folderIdForPath(path: string): number | null {
        return this.folderIdByPathSignal().get(path.replace(/\/+$/, '')) ?? null;
    }

    /** Both tool catalogs come from the one tool list, so they are in together. */
    private readonly toolsLoadedSignal = signal(false);
    /** `toolsRequest$` was started by a reload: a reload meanwhile shares it instead of asking again. */
    private toolsReloading = false;
    private readonly collectionsLoadedSignal = signal(false);
    /** Whether each list is in: until then an item missing from it is not known to be hidden from the user. */
    readonly pythonToolsLoaded = this.toolsLoadedSignal.asReadonly();
    readonly mcpToolsLoaded = this.toolsLoadedSignal.asReadonly();
    readonly collectionsLoaded = this.collectionsLoadedSignal.asReadonly();
    private storageTreeLoaded = false;

    private toolsRequest$?: Observable<{ python: SurfaceToolOption[]; mcp: SurfaceToolOption[] }>;
    private collectionsRequest$?: Observable<SurfaceCollectionOption[]>;
    private storageTreeRequest$?: Observable<StorageTreeNode[]>;

    constructor() {
        let seen = false;
        effect(() => {
            this.storageApi.refreshTick();
            if (!seen) {
                seen = true;
                return;
            }
            if (!this.storageTreeLoaded && !this.storageTreeRequest$) return;
            this.reloadStorageTree().pipe(takeUntilDestroyed(this.destroyRef)).subscribe();
        });
    }

    loadPythonTools(): Observable<SurfaceToolOption[]> {
        return this.loadTools().pipe(map((tools) => tools.python));
    }

    loadMcpTools(): Observable<SurfaceToolOption[]> {
        return this.loadTools().pipe(map((tools) => tools.mcp));
    }

    loadCollections(): Observable<SurfaceCollectionOption[]> {
        if (this.collectionsLoadedSignal()) return of(this.collectionsSignal());
        if (this.collectionsRequest$) return this.collectionsRequest$;
        this.collectionsRequest$ = this.collectionsService.getCollections().pipe(
            map((cols) => cols.map<SurfaceCollectionOption>((c) => ({ id: c.collection_id, name: c.collection_name }))),
            tap((cols) => {
                this.collectionsSignal.set(cols);
                this.collectionsLoadedSignal.set(true);
            }),
            finalize(() => (this.collectionsRequest$ = undefined)),
            shareReplay(1)
        );
        return this.collectionsRequest$;
    }

    loadStorageTree(): Observable<StorageTreeNode[]> {
        if (this.storageTreeLoaded) return of(this.storageTreeSignal());
        if (this.storageTreeRequest$) return this.storageTreeRequest$;
        this.storageTreeRequest$ = this.storageApi.tree().pipe(
            map((res) => {
                const meta = new Map<number, StorageFileMeta>();
                const folderIdByPath = new Map<string, number>();
                const nodes = res.tree.children ?? [];
                indexStorageNodes(nodes, meta, folderIdByPath);
                return { nodes, meta, folderIdByPath };
            }),
            tap(({ nodes, meta, folderIdByPath }) => {
                this.storageTreeSignal.set(nodes);
                this.storageFileMetaSignal.set(meta);
                this.folderIdByPathSignal.set(folderIdByPath);
                this.storageTreeLoaded = true;
            }),
            map(({ nodes }) => nodes),
            finalize(() => (this.storageTreeRequest$ = undefined)),
            shareReplay(1)
        );
        return this.storageTreeRequest$;
    }

    /** Both tool catalogs from the slim tool list, every page of it. */
    private loadTools(): Observable<{ python: SurfaceToolOption[]; mcp: SurfaceToolOption[] }> {
        if (this.toolsLoadedSignal()) return of({ python: this.pythonSignal(), mcp: this.mcpSignal() });
        if (this.toolsRequest$) return this.toolsRequest$;
        this.toolsRequest$ = this.fetchAllToolRows().pipe(
            map((rows) => ({
                python: rows
                    .filter((row) => row.kind === 'custom')
                    .map<SurfaceToolOption>((row) => ({
                        id: row.id,
                        name: row.name,
                        description: row.description,
                        kind: 'python',
                        built_in: row.built_in,
                        settingVariables: toolSettingVariables(row.setting_variables),
                    })),
                mcp: rows
                    .filter((row) => row.kind === 'mcp')
                    .map<SurfaceToolOption>((row) => ({ id: row.id, name: row.name, description: '', kind: 'mcp' })),
            })),
            tap(({ python, mcp }) => {
                this.pythonSignal.set(python);
                this.mcpSignal.set(mcp);
                this.toolsLoadedSignal.set(true);
            }),
            finalize(() => {
                this.toolsRequest$ = undefined;
                this.toolsReloading = false;
            }),
            shareReplay(1)
        );
        return this.toolsRequest$;
    }

    /** Every row of the tool list, a page at a time until the server has no next one. */
    private fetchAllToolRows(): Observable<ToolListRow[]> {
        const page$ = (offset: number) =>
            this.toolList.getToolList({ ...ALL_TOOLS, limit: TOOL_LIST_MAX_LIMIT, offset });
        return page$(0).pipe(
            expand((page, index) =>
                page.next === null || page.results.length === 0 ? EMPTY : page$((index + 1) * TOOL_LIST_MAX_LIMIT)
            ),
            reduce<{ results: ToolListRow[] }, ToolListRow[]>((rows, page) => [...rows, ...page.results], [])
        );
    }

    /** Asks for both tool catalogs again; reloads made before that reply share one request. */
    private reloadTools(): void {
        if (this.toolsReloading) return;
        this.toolsLoadedSignal.set(false);
        this.toolsRequest$ = undefined;
        this.toolsReloading = true;
    }

    reloadStorageTree(): Observable<StorageTreeNode[]> {
        this.storageTreeLoaded = false;
        this.storageTreeRequest$ = undefined;
        return this.loadStorageTree();
    }

    /** Force a re-fetch of the collection catalog (e.g. after a new one is created). */
    reloadCollections(): Observable<SurfaceCollectionOption[]> {
        this.collectionsLoadedSignal.set(false);
        this.collectionsRequest$ = undefined;
        return this.loadCollections();
    }

    reloadPythonTools(): Observable<SurfaceToolOption[]> {
        this.reloadTools();
        return this.loadPythonTools();
    }

    reloadMcpTools(): Observable<SurfaceToolOption[]> {
        this.reloadTools();
        return this.loadMcpTools();
    }

    reloadLoadedCatalogs(): void {
        if (this.toolsLoadedSignal()) this.reloadPythonTools().subscribe({ error: () => {} });
        if (this.collectionsLoadedSignal()) this.reloadCollections().subscribe({ error: () => {} });
        if (this.storageTreeLoaded) this.reloadStorageTree().subscribe({ error: () => {} });
    }
}
