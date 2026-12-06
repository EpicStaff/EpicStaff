import { DestroyRef, effect, inject, Injectable, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { Observable, of } from 'rxjs';
import { finalize, map, shareReplay, tap } from 'rxjs/operators';

import { StorageTreeNode } from '../../files/models/storage.models';
import { StorageApiService } from '../../files/services/storage-api.service';
import { CollectionsApiService } from '../../knowledge-sources/services/collections-api.service';
import { CustomToolsService } from '../../tools/services/custom-tools/custom-tools.service';
import { McpToolsService } from '../../tools/services/mcp-tools/mcp-tools.service';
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

@Injectable()
export class SurfaceCatalogsStore {
    private readonly pythonToolService = inject(CustomToolsService);
    private readonly mcpToolService = inject(McpToolsService);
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

    private readonly pythonLoadedSignal = signal(false);
    private readonly mcpLoadedSignal = signal(false);
    private readonly collectionsLoadedSignal = signal(false);
    /** Whether each list is in: until then an item missing from it is not known to be hidden from the user. */
    readonly pythonToolsLoaded = this.pythonLoadedSignal.asReadonly();
    readonly mcpToolsLoaded = this.mcpLoadedSignal.asReadonly();
    readonly collectionsLoaded = this.collectionsLoadedSignal.asReadonly();
    private storageTreeLoaded = false;

    private pythonRequest$?: Observable<SurfaceToolOption[]>;
    private mcpRequest$?: Observable<SurfaceToolOption[]>;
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
        if (this.pythonLoadedSignal()) return of(this.pythonSignal());
        if (this.pythonRequest$) return this.pythonRequest$;
        this.pythonRequest$ = this.pythonToolService.getPythonCodeTools().pipe(
            map((tools) =>
                tools.map<SurfaceToolOption>((t) => ({
                    id: t.id,
                    name: t.name,
                    description: t.description ?? '',
                    kind: 'python',
                    built_in: t.built_in,
                    settingVariables: toolSettingVariables(t.variables),
                }))
            ),
            tap((py) => {
                this.pythonSignal.set(py);
                this.pythonLoadedSignal.set(true);
            }),
            finalize(() => (this.pythonRequest$ = undefined)),
            shareReplay(1)
        );
        return this.pythonRequest$;
    }

    loadMcpTools(): Observable<SurfaceToolOption[]> {
        if (this.mcpLoadedSignal()) return of(this.mcpSignal());
        if (this.mcpRequest$) return this.mcpRequest$;
        this.mcpRequest$ = this.mcpToolService.getMcpTools().pipe(
            map((tools) =>
                tools.map<SurfaceToolOption>((t) => ({ id: t.id, name: t.name, description: '', kind: 'mcp' }))
            ),
            tap((mcp) => {
                this.mcpSignal.set(mcp);
                this.mcpLoadedSignal.set(true);
            }),
            finalize(() => (this.mcpRequest$ = undefined)),
            shareReplay(1)
        );
        return this.mcpRequest$;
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

    reloadStorageTree(): Observable<StorageTreeNode[]> {
        this.storageTreeLoaded = false;
        this.storageTreeRequest$ = undefined;
        return this.loadStorageTree();
    }

    addTool(tool: SurfaceToolOption): void {
        const target = tool.kind === 'python' ? this.pythonSignal : this.mcpSignal;
        target.update((cur) => [tool, ...cur.filter((t) => t.id !== tool.id)]);
    }

    /** Force a re-fetch of the collection catalog (e.g. after a new one is created). */
    reloadCollections(): Observable<SurfaceCollectionOption[]> {
        this.collectionsLoadedSignal.set(false);
        this.collectionsRequest$ = undefined;
        return this.loadCollections();
    }

    reloadPythonTools(): Observable<SurfaceToolOption[]> {
        this.pythonLoadedSignal.set(false);
        this.pythonRequest$ = undefined;
        return this.loadPythonTools();
    }

    reloadMcpTools(): Observable<SurfaceToolOption[]> {
        this.mcpLoadedSignal.set(false);
        this.mcpRequest$ = undefined;
        return this.loadMcpTools();
    }

    reloadLoadedCatalogs(): void {
        if (this.pythonLoadedSignal()) this.reloadPythonTools().subscribe({ error: () => {} });
        if (this.mcpLoadedSignal()) this.reloadMcpTools().subscribe({ error: () => {} });
        if (this.collectionsLoadedSignal()) this.reloadCollections().subscribe({ error: () => {} });
        if (this.storageTreeLoaded) this.reloadStorageTree().subscribe({ error: () => {} });
    }
}
