import { Dialog } from '@angular/cdk/dialog';
import { provideHttpClient, withInterceptors } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { ConfirmationDialogService } from '@shared/components';
import { EMPTY, map, Observable, of, Subject, throwError } from 'rxjs';

import { forbiddenInterceptor } from '../../../core/interceptors/forbidden.interceptor';
import { CurrentUserRefreshService } from '../../../services/auth/current-user-refresh.service';
import { ConfigService } from '../../../services/config';
import { ToastService } from '../../../services/notifications';
import { RecycleBinSettingsService } from '../../../services/recycle-bin';
import { entityRefusalEnvelope } from '../../../shared/testing/error-envelope.testing';
import { StorageItem, StorageRenameResponse, StorageTransferResponse } from '../models/storage.models';
import { StorageApiService } from './storage-api.service';
import { StorageTreeFacade } from './storage-tree-facade.service';

function file(path: string): StorageItem {
    return { name: path.split('/').pop() ?? path, path, type: 'file' };
}

const UNUSED = { used: false, items: [] };

describe('StorageTreeFacade', () => {
    let facade: StorageTreeFacade;
    let pendingMoves: Map<string, Subject<void>>;
    let confirm: ReturnType<typeof vi.fn>;
    let storageApi: {
        refreshTick: ReturnType<typeof signal<number>>;
        triggerRefresh: ReturnType<typeof vi.fn>;
        list: ReturnType<typeof vi.fn>;
        mkdir: ReturnType<typeof vi.fn>;
        downloadZip: ReturnType<typeof vi.fn>;
        move: ReturnType<typeof vi.fn>;
        delete: ReturnType<typeof vi.fn>;
        usage: ReturnType<typeof vi.fn>;
    };
    let toast: {
        success: ReturnType<typeof vi.fn>;
        error: ReturnType<typeof vi.fn>;
        warning: ReturnType<typeof vi.fn>;
        info: ReturnType<typeof vi.fn>;
    };

    beforeEach(() => {
        pendingMoves = new Map();
        confirm = vi.fn(() => of(true));
        storageApi = {
            refreshTick: signal(0),
            triggerRefresh: vi.fn(),
            list: vi.fn(() => of([])),
            mkdir: vi.fn((path: string) => of({ path, created: true })),
            downloadZip: vi.fn(() => of({ blob: new Blob(['zip']), skipped: { count: 0, names: [] } })),
            delete: vi.fn(() => of(undefined)),
            usage: vi.fn(() => of({ flows: UNUSED, surfaces: UNUSED, agents: UNUSED })),
            move: vi.fn((from: string, to: string): Observable<StorageTransferResponse> => {
                const request = new Subject<void>();
                pendingMoves.set(from, request);
                return request.pipe(map(() => ({ from, to, recycle_bin_purged: [] })));
            }),
        };
        toast = { success: vi.fn(), error: vi.fn(), warning: vi.fn(), info: vi.fn() };

        TestBed.configureTestingModule({
            providers: [
                StorageTreeFacade,
                { provide: StorageApiService, useValue: storageApi },
                { provide: ToastService, useValue: toast },
                { provide: ConfirmationDialogService, useValue: { confirm } },
                { provide: RecycleBinSettingsService, useValue: { retentionDays: signal(7) } },
                { provide: Dialog, useValue: {} },
            ],
        });
        facade = TestBed.inject(StorageTreeFacade);
    });

    function succeed(path: string): void {
        const request = pendingMoves.get(path)!;
        request.next();
        request.complete();
    }

    function fail(path: string): void {
        pendingMoves.get(path)!.error(new Error('move failed'));
    }

    it('moves the selection one item at a time, keeps going past a failure and reloads the tree', () => {
        const items = [file('a.txt'), file('b.txt'), file('c.txt')];
        facade.onContextAction({ action: 'move', item: items[0], selectedItems: items, targetPath: 'dest' });

        expect(storageApi.move.mock.calls).toEqual([['a.txt', 'dest']]);
        succeed('a.txt');
        fail('b.txt');
        succeed('c.txt');

        expect(storageApi.move.mock.calls.map(([from]) => from as string)).toEqual(['a.txt', 'b.txt', 'c.txt']);
        expect(toast.warning).toHaveBeenCalledWith(expect.stringContaining('b.txt'));
        expect(storageApi.list).toHaveBeenCalledWith('');
    });

    it('removes the empty new folder when every grouped move fails', () => {
        const items = [file('a.txt'), file('b.txt')];
        facade.onContextAction({ action: 'group-selected', item: items[0], selectedItems: items });

        expect(storageApi.mkdir).toHaveBeenCalledWith('New Folder');
        fail('a.txt');
        fail('b.txt');

        expect(storageApi.delete).toHaveBeenCalledWith(['New Folder']);
        expect(toast.error).toHaveBeenCalled();
    });

    it('deletes only after the user confirms', () => {
        const item = file('report.txt');
        confirm.mockReturnValueOnce(of(false));

        facade.onContextAction({ action: 'delete', item, selectedItems: [item] });
        expect(storageApi.delete).not.toHaveBeenCalled();

        facade.onContextAction({ action: 'delete', item, selectedItems: [item] });
        expect(storageApi.delete).toHaveBeenCalledWith(['report.txt']);
    });
    it('reloads the tree even when every move fails', () => {
        const items = [file('a.txt'), file('b.txt')];
        facade.onContextAction({ action: 'move', item: items[0], selectedItems: items, targetPath: '/' });

        fail('a.txt');
        fail('b.txt');

        expect(toast.error).toHaveBeenCalled();
        expect(storageApi.list).toHaveBeenCalledWith('');
    });

    it('clears the previewed file only when it was actually moved', () => {
        const items = [file('a.txt'), file('b.txt')];
        facade.selectedFile.set(items[1]);
        facade.onContextAction({ action: 'move', item: items[0], selectedItems: items, targetPath: 'dest' });

        succeed('a.txt');
        fail('b.txt');

        expect(facade.selectedFile()).toBe(items[1]);
    });

    it('reloads the tree when creating the group folder fails', () => {
        const items = [file('a.txt'), file('b.txt')];
        storageApi.mkdir.mockReturnValueOnce(throwError(() => new Error('mkdir failed')));

        facade.onContextAction({ action: 'group-selected', item: items[0], selectedItems: items });

        expect(storageApi.move).not.toHaveBeenCalled();
        expect(toast.error).toHaveBeenCalled();
        expect(storageApi.list).toHaveBeenCalledWith('');
    });

    it('keeps the new folder when its moves failed on the client but the server has contents in it', () => {
        storageApi.list.mockImplementation((path: string) =>
            of(path === 'New Folder' ? [file('New Folder/a.txt')] : [])
        );
        const items = [file('a.txt'), file('b.txt')];
        facade.onContextAction({ action: 'group-selected', item: items[0], selectedItems: items });

        fail('a.txt');
        fail('b.txt');

        expect(storageApi.list).toHaveBeenCalledWith('New Folder');
        expect(storageApi.delete).not.toHaveBeenCalled();
    });

    it('groups into the folder the server created when the name was taken by an item the user cannot see', () => {
        storageApi.mkdir.mockReturnValueOnce(of({ path: 'New Folder #2', created: true }));
        const items = [file('a.txt'), file('b.txt')];
        facade.onContextAction({ action: 'group-selected', item: items[0], selectedItems: items });

        succeed('a.txt');
        succeed('b.txt');

        expect(storageApi.move.mock.calls).toEqual([
            ['a.txt', 'New Folder #2'],
            ['b.txt', 'New Folder #2'],
        ]);
        expect(toast.success).toHaveBeenCalledWith('2 items grouped into "New Folder #2"');
    });

    it('tells the user which files a download left out', () => {
        // jsdom has no object URLs; the download itself is not what this checks.
        Object.assign(URL, { createObjectURL: () => 'blob:zip', revokeObjectURL: () => undefined });
        storageApi.downloadZip.mockReturnValueOnce(
            of({ blob: new Blob(['zip']), skipped: { count: 1, names: ['docs/a.txt'] } })
        );

        facade.onContextAction({ action: 'download-selected', item: file('docs'), selectedItems: [file('docs')] });

        expect(toast.warning).toHaveBeenCalledWith(
            "1 file was left out of the download because you can't export it: docs/a.txt."
        );
    });

    it('keeps the new folder when at least one grouped move succeeded', () => {
        const items = [file('a.txt'), file('b.txt')];
        facade.onContextAction({ action: 'group-selected', item: items[0], selectedItems: items });

        succeed('a.txt');
        fail('b.txt');

        expect(storageApi.delete).not.toHaveBeenCalled();
    });

    it('escapes the names of the flows that use the item in the delete warning', () => {
        storageApi.usage.mockReturnValue(
            of({
                flows: { used: true, items: [{ id: 2, name: '<b>x</b>' }] },
                surfaces: UNUSED,
                agents: UNUSED,
            })
        );
        const item = file('report.txt');

        facade.onContextAction({ action: 'delete', item, selectedItems: [item] });

        const { caution } = confirm.mock.calls[0][0] as { caution: string };
        expect(caution).toContain('<strong>&lt;b&gt;x&lt;/b&gt;</strong>');
        expect(caution).not.toContain('<b>x</b>');
    });

    it('checks the usage of every path in a bulk delete and deletes them all on confirm', () => {
        const items = [file('a.txt'), file('b.txt')];

        facade.onContextAction({ action: 'delete-selected', item: items[0], selectedItems: items });

        expect(storageApi.usage).toHaveBeenCalledWith(['a.txt', 'b.txt']);
        expect(storageApi.delete).toHaveBeenCalledWith(['a.txt', 'b.txt']);
    });

    it('still asks and deletes on confirm when the usage check fails', () => {
        storageApi.usage.mockReturnValue(throwError(() => new Error('usage failed')));
        const item = file('report.txt');

        facade.onContextAction({ action: 'delete', item, selectedItems: [item] });

        expect(confirm).toHaveBeenCalledTimes(1);
        expect(storageApi.delete).toHaveBeenCalledWith(['report.txt']);
    });

    it('opens one dialog and deletes once when delete is triggered again while the usage check is pending', () => {
        const pendingUsage = new Subject<unknown>();
        storageApi.usage.mockReturnValue(pendingUsage);
        const item = file('report.txt');

        facade.onContextAction({ action: 'delete', item, selectedItems: [item] });
        facade.onContextAction({ action: 'delete', item, selectedItems: [item] });
        pendingUsage.next({ flows: UNUSED, surfaces: UNUSED, agents: UNUSED });
        pendingUsage.complete();

        expect(confirm).toHaveBeenCalledTimes(1);
        expect(storageApi.delete).toHaveBeenCalledTimes(1);
    });
});

describe('StorageTreeFacade merge refresh', () => {
    let facade: StorageTreeFacade;
    let toast: {
        error: ReturnType<typeof vi.fn>;
        success: ReturnType<typeof vi.fn>;
        warning: ReturnType<typeof vi.fn>;
    };
    let listByPath: Map<string, () => Observable<StorageItem[]>>;
    let storageApi: {
        refreshTick: ReturnType<typeof signal<number>>;
        triggerRefresh: ReturnType<typeof vi.fn>;
        list: ReturnType<typeof vi.fn>;
    };

    function item(name: string, type: 'file' | 'folder', extra: Partial<StorageItem> = {}): StorageItem {
        return { id: name.length, name, path: name, type, ...extra };
    }

    beforeEach(() => {
        listByPath = new Map();
        toast = { error: vi.fn(), success: vi.fn(), warning: vi.fn() };
        storageApi = {
            refreshTick: signal(0),
            triggerRefresh: vi.fn(),
            list: vi.fn((path: string) => listByPath.get(path)?.() ?? of([])),
        };
        TestBed.configureTestingModule({
            providers: [
                StorageTreeFacade,
                { provide: StorageApiService, useValue: storageApi },
                { provide: ToastService, useValue: toast },
                { provide: ConfirmationDialogService, useValue: {} },
                { provide: Dialog, useValue: {} },
            ],
        });
        facade = TestBed.inject(StorageTreeFacade);
    });

    it('keeps expanded folders expanded with refreshed children, and drops children of collapsed ones', () => {
        const oldChild: StorageItem = { name: 'old.csv', path: 'reports/old.csv', type: 'file' };
        facade.treeData.set([
            { ...item('reports', 'folder'), isExpanded: true, children: [oldChild] },
            {
                ...item('archive', 'folder'),
                isExpanded: false,
                children: [{ name: 'x', path: 'archive/x', type: 'file' }],
            },
        ]);
        listByPath.set('', () => of([item('reports', 'folder'), item('archive', 'folder'), item('notes.txt', 'file')]));
        listByPath.set('reports', () => of([item('q1.csv', 'file'), item('q2.csv', 'file')]));

        facade.reloadTreePreservingExpansion();

        const [reports, archive, notes] = facade.treeData();
        expect(reports.isExpanded).toBe(true);
        expect(reports.children?.map((child) => child.path)).toEqual(['reports/q1.csv', 'reports/q2.csv']);
        expect(archive.isExpanded).toBeFalsy();
        expect(archive.children).toBeUndefined();
        expect(notes.path).toBe('notes.txt');
        expect(storageApi.list).not.toHaveBeenCalledWith('archive');
    });

    it('refreshes nested expanded folders level by level', () => {
        facade.treeData.set([
            {
                ...item('a', 'folder'),
                isExpanded: true,
                children: [{ ...item('b', 'folder'), path: 'a/b', isExpanded: true, children: [] }],
            },
        ]);
        listByPath.set('', () => of([item('a', 'folder')]));
        listByPath.set('a', () => of([item('b', 'folder')]));
        listByPath.set('a/b', () => of([item('deep.txt', 'file')]));

        facade.reloadTreePreservingExpansion();

        expect(facade.treeData()[0].children?.[0].children?.map((child) => child.path)).toEqual(['a/b/deep.txt']);
    });

    it('cancels an outdated reload, including its nested requests, so its result never lands', () => {
        facade.treeData.set([{ ...item('reports', 'folder'), isExpanded: true, children: [] }]);
        const olderNested = new Subject<StorageItem[]>();
        const newerRoot = new Subject<StorageItem[]>();
        const rootResponses = [of([item('reports', 'folder')]), newerRoot];
        listByPath.set('', () => rootResponses.shift()!);
        listByPath.set('reports', () => olderNested);

        facade.reloadTreePreservingExpansion();
        expect(olderNested.observed).toBe(true);
        facade.reloadTreePreservingExpansion();

        expect(olderNested.observed).toBe(false);
        newerRoot.next([item('newer.txt', 'file')]);
        newerRoot.complete();
        expect(facade.treeData().map((node) => node.path)).toEqual(['newer.txt']);
        expect(facade.isLoading()).toBe(false);
    });

    it('keeps the previous children of a sub-level whose request failed', () => {
        const kept: StorageItem = { name: 'kept.csv', path: 'reports/kept.csv', type: 'file' };
        facade.treeData.set([{ ...item('reports', 'folder'), isExpanded: true, children: [kept] }]);
        listByPath.set('', () => of([item('reports', 'folder')]));
        listByPath.set('reports', () => throwError(() => new Error('sub-level failed')));

        facade.reloadTreePreservingExpansion();

        expect(facade.treeData()[0].children).toEqual([kept]);
        expect(toast.error).not.toHaveBeenCalled();
    });
});

describe('StorageTreeFacade refreshTick', () => {
    it('runs exactly one root list per refresh tick, even though the refresh sets treeData', () => {
        const refreshTick = signal(0);
        let listResponse = 0;
        // Without the untracked() fix the refresh loops synchronously. After 10 calls the mock stops
        // emitting, so treeData stops changing, the loop settles, and the assertion below reports the
        // call count instead of the test worker running out of memory.
        const list = vi.fn((path: string): Observable<StorageItem[]> => {
            listResponse += 1;
            if (path !== '') return of([]);
            if (listResponse > 10) return EMPTY;
            // A new array every time, so every refresh really changes treeData.
            return of([{ name: `f${listResponse}.txt`, path: `f${listResponse}.txt`, type: 'file' }]);
        });
        TestBed.configureTestingModule({
            providers: [
                StorageTreeFacade,
                {
                    provide: StorageApiService,
                    useValue: { refreshTick, triggerRefresh: () => refreshTick.update((tick) => tick + 1), list },
                },
                { provide: ToastService, useValue: { error: vi.fn() } },
                { provide: ConfirmationDialogService, useValue: {} },
                { provide: Dialog, useValue: {} },
            ],
        });
        const facade = TestBed.inject(StorageTreeFacade);
        const rootListCalls = (): number => list.mock.calls.filter(([path]) => path === '').length;
        facade.init({ watchRefreshTick: true });
        for (let flush = 0; flush < 5; flush += 1) TestBed.tick();
        expect(rootListCalls()).toBe(1); // the initial load, and nothing re-triggered by its treeData change

        TestBed.inject(StorageApiService).triggerRefresh();
        for (let flush = 0; flush < 5; flush += 1) TestBed.tick();

        expect(rootListCalls()).toBe(2);
        expect(facade.treeData().length).toBe(1);
    });
});

describe('StorageTreeFacade rename', () => {
    it('names and selects the "#N" item the server made when a hidden item holds the name', () => {
        const success = vi.fn();
        const rename = (): Observable<StorageRenameResponse> => of({ from: 'docs/notes.txt', to: 'docs/memo #2.txt' });
        TestBed.configureTestingModule({
            providers: [
                StorageTreeFacade,
                {
                    provide: StorageApiService,
                    useValue: { refreshTick: signal(0), triggerRefresh: vi.fn(), list: vi.fn(() => of([])), rename },
                },
                { provide: ToastService, useValue: { error: vi.fn(), success } },
                { provide: ConfirmationDialogService, useValue: {} },
                { provide: Dialog, useValue: {} },
            ],
        });
        const facade = TestBed.inject(StorageTreeFacade);
        facade.selectedFile.set(file('docs/notes.txt'));

        facade.onContextAction({ action: 'rename', item: file('docs/memo.txt'), renameFromPath: 'docs/notes.txt' });

        expect(success).toHaveBeenCalledWith('Renamed to "memo #2.txt"');
        expect(facade.selectedFile()).toEqual(
            expect.objectContaining({ path: 'docs/memo #2.txt', name: 'memo #2.txt' })
        );
    });
});

describe('StorageTreeFacade refused by a per-item rule', () => {
    const storageUrl = '/api/storage/';
    const refusalSentence = `You can't delete the file "report.txt": your role does not have Delete on it.`;
    const refusal = entityRefusalEnvelope(refusalSentence, {
        denied_entities: [{ entity_type: 'file', id: 7, name: 'report.txt', action: 'delete' }],
    });
    let facade: StorageTreeFacade;
    let http: HttpTestingController;
    let toastError: ReturnType<typeof vi.fn>;

    beforeEach(() => {
        toastError = vi.fn();
        TestBed.configureTestingModule({
            providers: [
                StorageTreeFacade,
                StorageApiService,
                provideHttpClient(withInterceptors([forbiddenInterceptor])),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: '/api/' } },
                { provide: CurrentUserRefreshService, useValue: {} },
                { provide: ToastService, useValue: { success: vi.fn(), error: toastError, info: vi.fn() } },
                { provide: ConfirmationDialogService, useValue: { confirm: () => of(true) } },
                { provide: RecycleBinSettingsService, useValue: { retentionDays: signal(7) } },
                { provide: Dialog, useValue: {} },
            ],
        });
        facade = TestBed.inject(StorageTreeFacade);
        http = TestBed.inject(HttpTestingController);
    });

    afterEach(() => http.verify());

    it.each([
        ['one item', 'delete' as const, [file('report.txt')]],
        ['a selection', 'delete-selected' as const, [file('report.txt'), file('notes.txt')]],
    ])('shows one toast, the refusal naming the item, when deleting %s is refused', (_case, action, items) => {
        facade.onContextAction({ action, item: items[0], selectedItems: items });
        const unused = { used: false, items: [] };
        http.expectOne(`${storageUrl}usage/`).flush({ flows: unused, surfaces: unused, agents: unused });
        http.expectOne(`${storageUrl}delete/`).flush(refusal, { status: 403, statusText: 'Forbidden' });

        expect(toastError.mock.calls).toEqual([[refusalSentence]]);
    });
});
