import { Dialog } from '@angular/cdk/dialog';
import { OverlayContainer } from '@angular/cdk/overlay';
import { Component, signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { By } from '@angular/platform-browser';
import { ConfirmationDialogService } from '@shared/components';
import { ActionCode, ResourceCode } from '@shared/models';
import { EMPTY, of } from 'rxjs';

import { PermissionsService } from '../../../../../../../../services/auth/permissions.service';
import { ConfigService } from '../../../../../../../../services/config';
import { ToastService } from '../../../../../../../../services/notifications';
import { StorageApiService } from '../../../../../../../files/services/storage-api.service';
import { CollectionsStorageService } from '../../../../../../../knowledge-sources/services/collections-storage.service';
import { AgentSurfacePlace } from '../../../../../../models/agent-definition.model';
import {
    PartialUpdateSurfaceRequest,
    Surface,
    SurfacePythonTool,
    SurfaceStorageItem,
} from '../../../../../../models/surface.model';
import { SurfaceToolOption } from '../../../../../../models/surface-card.model';
import { SurfaceCategoryId } from '../../../../../../models/surface-category.model';
import { SurfaceCatalogsStore } from '../../../../../../services/surface-catalogs-store.service';
import { ToolDragService } from '../../../../../../services/tool-drag.service';
import { SurfaceCardComponent } from './surface-card.component';
import { SurfaceKnowledgeAdvancedComponent } from './surface-knowledge-advanced/surface-knowledge-advanced.component';

const SURFACE: Surface = {
    id: 5,
    org: 1,
    name: 'Research',
    instructions: '',
    owner_agent: null,
    labels: [],
    python_tools: [{ python_tool: 1, mode: 'deny' }],
    mcp_tools: [
        { mcp_tool: 2, mode: 'deny' },
        { mcp_tool: 3, mode: 'allow' },
    ],
    storage_items: [],
    knowledge: [],
    created_at: '',
    updated_at: '',
    created_by: null,
    last_edited_by: null,
    last_edited_at: null,
};

/** A tool whose connection must set `db_uri`, as a database search tool does. */
const DATABASE_TOOL: SurfaceToolOption = {
    id: 4,
    name: 'Database Search',
    description: 'Search a database.',
    kind: 'python',
    built_in: true,
    settingVariables: [
        { name: 'db_uri', type: 'string', description: '', inputType: 'user_input', mustBeSet: true },
        { name: 'read_only', type: 'boolean', description: '', inputType: 'user_input', mustBeSet: false },
    ],
};

const CATALOGS: Partial<SurfaceCatalogsStore> = {
    pythonTools: signal([DATABASE_TOOL]).asReadonly(),
    mcpTools: signal<SurfaceToolOption[]>([]).asReadonly(),
    pythonToolsLoaded: signal(false).asReadonly(),
    mcpToolsLoaded: signal(false).asReadonly(),
    collectionsLoaded: signal(false).asReadonly(),
    loadPythonTools: () => EMPTY,
    loadMcpTools: () => EMPTY,
    loadCollections: () => EMPTY,
    loadStorageTree: () => EMPTY,
};

@Component({
    selector: 'app-surface-knowledge-advanced',
    template: '',
    providers: [{ provide: SurfaceKnowledgeAdvancedComponent, useExisting: KnowledgeAdvancedStubComponent }],
})
class KnowledgeAdvancedStubComponent {
    readonly invalidConfig = signal(false);
    readonly flush = vi.fn();
}

function render(template = '', toast: Partial<ToastService> = {}): ComponentFixture<SurfaceCardComponent> {
    TestBed.configureTestingModule({
        providers: [
            { provide: SurfaceCatalogsStore, useValue: CATALOGS },
            { provide: StorageApiService, useValue: {} },
            { provide: ToastService, useValue: toast },
            { provide: CollectionsStorageService, useValue: {} },
            { provide: Dialog, useValue: {} },
            { provide: ConfirmationDialogService, useValue: {} },
            { provide: PermissionsService, useValue: { can: () => true } },
        ],
    });
    TestBed.overrideComponent(SurfaceCardComponent, {
        set: { template, imports: template ? [KnowledgeAdvancedStubComponent] : [] },
    });
    const fixture = TestBed.createComponent(SurfaceCardComponent);
    fixture.componentRef.setInput('surface', SURFACE);
    fixture.detectChanges();
    return fixture;
}

// jsdom has no ResizeObserver; the overflow tooltips on the card name and knowledge rows need it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
afterEach(() => vi.unstubAllGlobals());

describe('SurfaceCardComponent tool modes', () => {
    it('sends each stored tool mode back unchanged instead of rewriting deny to allow', () => {
        const request = render().componentInstance.buildCreateRequest('Research copy');

        expect(request.python_tools).toEqual([
            { python_tool: 1, mode: 'deny', name: '', description: '', settings: {} },
        ]);
        expect(request.mcp_tools).toEqual([
            { mcp_tool: 2, mode: 'deny' },
            { mcp_tool: 3, mode: 'allow' },
        ]);
    });

    it('sends a newly selected tool as allow', () => {
        const card = render().componentInstance;
        const sent: PartialUpdateSurfaceRequest[] = [];
        card.surfaceChange.subscribe((change) => sent.push(change));

        card.onToolsChange(['python:1', 'mcp:2', 'mcp:3', 'mcp:9']);

        expect(sent.at(-1)?.mcp_tools).toContainEqual({ mcp_tool: 9, mode: 'allow' });
    });

    it('switches a tool between allow and deny', () => {
        const card = render().componentInstance;

        card.toggleToolMode('mcp:3');
        expect(card.buildCreateRequest('Research copy').mcp_tools).toContainEqual({ mcp_tool: 3, mode: 'deny' });

        card.toggleToolMode('python:1');
        expect(card.buildCreateRequest('Research copy').python_tools).toEqual([
            { python_tool: 1, mode: 'allow', name: '', description: '', settings: {} },
        ]);
    });
});

describe('SurfaceCardComponent invalid knowledge settings', () => {
    /** The card on its knowledge tab, expanded, with the advanced settings open and holding an invalid edit. */
    function renderWithInvalidKnowledge(): {
        fixture: ComponentFixture<SurfaceCardComponent>;
        advanced: KnowledgeAdvancedStubComponent;
        warning: ReturnType<typeof vi.fn>;
    } {
        const warning = vi.fn();
        const fixture = render('@if (collectionAdvancedOpen()) { <app-surface-knowledge-advanced /> }', { warning });
        const card = fixture.componentInstance;
        card.activeTab.set(ResourceCode.KnowledgeSources);
        card.expanded.set(true);
        card.collectionAdvancedOpen.set(true);
        fixture.detectChanges();
        const advanced = advancedSettings(fixture)!;
        advanced.invalidConfig.set(true);
        return { fixture, advanced, warning };
    }

    function advancedSettings(fixture: ComponentFixture<SurfaceCardComponent>): KnowledgeAdvancedStubComponent | null {
        return fixture.debugElement.query(By.directive(KnowledgeAdvancedStubComponent))?.componentInstance ?? null;
    }

    it('keeps the settings open, the knowledge tab shown and the card expanded, and warns, instead of dropping the edit', () => {
        const { fixture, warning } = renderWithInvalidKnowledge();
        const card = fixture.componentInstance;

        card.toggleCollectionAdvanced();
        card.selectTab(ResourceCode.Tools);
        card.toggleExpand();
        fixture.detectChanges();

        expect(advancedSettings(fixture)).not.toBeNull();
        expect(card.activeTab()).toBe(ResourceCode.KnowledgeSources);
        expect(card.expanded()).toBe(true);
        expect(warning).toHaveBeenCalled();
    });
});

const DETAILS_SURFACE: Surface = {
    id: 5,
    org: 1,
    name: 'Surface_1',
    instructions: '',
    owner_agent: null,
    labels: [],
    python_tools: [],
    mcp_tools: [],
    storage_items: [],
    knowledge: [],
    created_at: '2026-03-12T13:28:23Z',
    updated_at: '2026-03-13T09:00:00Z',
    created_by: { id: 1, display_name: 'Ivan Bohun', avatar_url: null },
    last_edited_by: { id: 2, display_name: 'Olena Petrenko', avatar_url: null },
    last_edited_at: '2026-03-13T09:00:00Z',
};

interface RenderMenuOptions {
    canWrite: boolean;
    isShared?: boolean;
    showMeta?: boolean;
    readOnly?: boolean;
    catalogs?: Partial<SurfaceCatalogsStore>;
    surfacePlaces?: AgentSurfacePlace[];
    currentPlace?: SurfaceCategoryId;
    isRealtimeEnabled?: boolean;
}

function renderMenu(options: RenderMenuOptions): {
    fixture: ComponentFixture<SurfaceCardComponent>;
    host: HTMLElement;
    overlay: HTMLElement;
} {
    TestBed.configureTestingModule({
        providers: [
            {
                provide: PermissionsService,
                useValue: { can: () => options.canWrite, canAny: () => options.canWrite },
            },
            {
                provide: SurfaceCatalogsStore,
                useValue: {
                    pythonTools: signal([]),
                    mcpTools: signal([]),
                    pythonToolsLoaded: signal(false),
                    mcpToolsLoaded: signal(false),
                    collectionsLoaded: signal(false),
                    collections: signal([]),
                    storageTree: signal([]),
                    storageFileMeta: signal(new Map()),
                    ...options.catalogs,
                },
            },
            { provide: StorageApiService, useValue: {} },
            { provide: CollectionsStorageService, useValue: {} },
            { provide: ToastService, useValue: {} },
            { provide: ConfirmationDialogService, useValue: {} },
            { provide: ConfigService, useValue: { isRealtimeEnabled: options.isRealtimeEnabled ?? false } },
        ],
    });
    const fixture = TestBed.createComponent(SurfaceCardComponent);
    fixture.componentRef.setInput('surface', DETAILS_SURFACE);
    fixture.componentRef.setInput('surfacePlaces', options.surfacePlaces ?? []);
    fixture.componentRef.setInput('currentPlace', options.currentPlace ?? null);
    fixture.componentRef.setInput('isShared', options.isShared ?? false);
    fixture.componentRef.setInput('showMeta', options.showMeta ?? false);
    fixture.componentRef.setInput('readOnly', options.readOnly ?? false);
    fixture.detectChanges();
    const overlay = TestBed.inject(OverlayContainer).getContainerElement();
    return { fixture, host: fixture.nativeElement as HTMLElement, overlay };
}

function moreButton(host: HTMLElement): HTMLButtonElement | null {
    return host.querySelector<HTMLButtonElement>('[aria-label="More actions"]');
}

function openMenu(fixture: ComponentFixture<SurfaceCardComponent>): void {
    moreButton(fixture.nativeElement)!.click();
    fixture.detectChanges();
}

function menuItemLabels(overlay: HTMLElement): string[] {
    return Array.from(overlay.querySelectorAll('.surface-card__menu-item')).map(
        (item) => item.textContent?.trim() ?? ''
    );
}

describe('SurfaceCardComponent "View usage" action', () => {
    const usedByButton = (host: HTMLElement): HTMLButtonElement | null => host.querySelector('.surface-card__used-by');

    it.each([
        { when: 'on a shared surface', options: { canWrite: true, isShared: true }, offered: true },
        { when: 'without permission to read surfaces', options: { canWrite: false }, offered: false },
    ])('is offered $when: $offered', ({ options, offered }) => {
        const { host } = renderMenu(options);

        expect(usedByButton(host)?.textContent?.includes('View usage') ?? false).toBe(offered);
    });
});

describe('SurfaceCardComponent "Delete surface"', () => {
    const deleteButton = (host: HTMLElement) => host.querySelector('[aria-label="Delete surface"]');

    it('is not offered on a shared surface shown under an agent the user cannot edit', () => {
        const { fixture, host } = renderMenu({ canWrite: true, isShared: true, readOnly: true });
        fixture.componentRef.setInput('agentReadOnly', true);
        fixture.detectChanges();

        expect(deleteButton(host)).toBeNull();
    });

    it('is offered on an agent-specific surface', () => {
        const { host } = renderMenu({ canWrite: true });

        expect(deleteButton(host)).not.toBeNull();
    });
});

describe('SurfaceCardComponent more menu by permission', () => {
    it.each([
        {
            surface: 'a shared surface opened from Shared Surfaces',
            options: { canWrite: true, isShared: true, showMeta: true },
            items: ['Duplicate', 'View details'],
            places: false,
        },
        {
            surface: 'a surface owned by an agent',
            options: { canWrite: true },
            items: ['Duplicate', 'Make shared', 'View details'],
            places: false,
        },
        {
            surface: 'a shared surface shown under an agent, above the place checkboxes',
            options: { canWrite: true, isShared: true, readOnly: true },
            items: ['Make agent-specific copy', 'View details'],
            places: true,
        },
        {
            surface: 'a surface, for a user who can only read surfaces',
            options: { canWrite: false, isShared: true, showMeta: true, readOnly: true },
            items: ['View details'],
            places: false,
        },
    ])('lists $items on $surface', ({ options, items, places }) => {
        const { fixture, overlay } = renderMenu(options);

        openMenu(fixture);

        expect(menuItemLabels(overlay)).toEqual(items);
        expect(overlay.querySelector('.surface-card__places') !== null).toBe(places);
    });
});

describe('SurfaceCardComponent "Remove all files"', () => {
    it('keeps the rows of files the user cannot see', () => {
        TestBed.configureTestingModule({
            providers: [
                { provide: PermissionsService, useValue: { can: () => true, canAny: () => true } },
                {
                    provide: SurfaceCatalogsStore,
                    useValue: {
                        pythonTools: signal([]),
                        mcpTools: signal([]),
                        pythonToolsLoaded: signal(false),
                        mcpToolsLoaded: signal(false),
                        collectionsLoaded: signal(false),
                        collections: signal([]),
                        storageTree: signal([
                            { id: 7, name: 'report.pdf', path: 'report.pdf', type: 'file', children: null },
                        ]),
                        storageFileMeta: signal(new Map()),
                    },
                },
                { provide: CollectionsStorageService, useValue: {} },
                { provide: ToastService, useValue: {} },
                { provide: ConfirmationDialogService, useValue: { confirm: () => of(true) } },
                { provide: ConfigService, useValue: { isRealtimeEnabled: false } },
            ],
        });
        const hidden: SurfaceStorageItem = {
            storage_file: null,
            can_list: 'unset',
            can_view: 'allow',
            can_edit: 'unset',
            can_delete: 'unset',
            reference_names: { storage_file: 'salaries.xlsx' },
        };
        const fixture = TestBed.createComponent(SurfaceCardComponent);
        fixture.componentRef.setInput('surface', {
            ...DETAILS_SURFACE,
            storage_items: [
                { storage_file: 7, can_list: 'allow', can_view: 'allow', can_edit: 'unset', can_delete: 'unset' },
                hidden,
            ],
        });
        fixture.componentRef.setInput('hideHeader', true);
        fixture.componentRef.setInput('activeTab', ResourceCode.Files);
        fixture.detectChanges();
        const sent: PartialUpdateSurfaceRequest[] = [];
        fixture.componentInstance.surfaceChange.subscribe((patch) => sent.push(patch));

        (fixture.nativeElement as HTMLElement)
            .querySelector<HTMLButtonElement>('[aria-label^="Remove all files"]')
            ?.click();

        expect(sent).toEqual([{ storage_items: [hidden] }]);
    });
});

/** A cold compile of the confirmation dialog's import graph can pass Vitest's 5 s default on a busy machine. */
const DIALOG_TEST_TIMEOUT_MS = 20_000;

describe('SurfaceCardComponent file access rows', { timeout: DIALOG_TEST_TIMEOUT_MS }, () => {
    const { Read, Create, Update, Delete } = ActionCode;

    /** `general_folder/theory.txt`: the reader holds every action on the folder, View only on the file. */
    const STORAGE_TREE = [
        {
            id: 30,
            name: 'general_folder',
            path: 'general_folder/',
            type: 'folder',
            entity_actions_allowed: [Read, Create, Update, Delete],
            children: [
                {
                    id: 31,
                    name: 'theory.txt',
                    path: 'general_folder/theory.txt',
                    type: 'file',
                    entity_actions_allowed: [Read],
                    children: null,
                },
            ],
        },
    ];

    function storageItem(storageFile: number, access: Partial<SurfaceStorageItem> = {}): SurfaceStorageItem {
        return {
            storage_file: storageFile,
            can_list: 'unset',
            can_view: 'unset',
            can_edit: 'unset',
            can_delete: 'unset',
            ...access,
        };
    }

    const FOLDER_ROW = storageItem(30, { can_list: 'allow', can_view: 'allow' });

    /** The card on its Files tab over `storageItems`, with the app's confirmation dialog. */
    function renderFiles(storageItems: SurfaceStorageItem[]): {
        fixture: ComponentFixture<SurfaceCardComponent>;
        host: HTMLElement;
        sent: PartialUpdateSurfaceRequest[];
    } {
        TestBed.configureTestingModule({
            providers: [
                {
                    provide: PermissionsService,
                    useValue: { can: () => true, canAny: () => true, loadCatalog: () => EMPTY },
                },
                {
                    provide: SurfaceCatalogsStore,
                    useValue: {
                        pythonTools: signal([]),
                        mcpTools: signal([]),
                        pythonToolsLoaded: signal(false),
                        mcpToolsLoaded: signal(false),
                        collectionsLoaded: signal(false),
                        collections: signal([]),
                        storageTree: signal(STORAGE_TREE),
                        storageFileMeta: signal(new Map()),
                        loadStorageTree: () => EMPTY,
                    },
                },
                { provide: CollectionsStorageService, useValue: {} },
                { provide: ToastService, useValue: {} },
                { provide: ConfigService, useValue: { isRealtimeEnabled: false } },
            ],
        });
        const fixture = TestBed.createComponent(SurfaceCardComponent);
        fixture.componentRef.setInput('surface', { ...DETAILS_SURFACE, storage_items: storageItems });
        fixture.componentRef.setInput('hideHeader', true);
        fixture.componentRef.setInput('activeTab', ResourceCode.Files);
        fixture.detectChanges();
        const sent: PartialUpdateSurfaceRequest[] = [];
        fixture.componentInstance.surfaceChange.subscribe((patch) => sent.push(patch));
        return { fixture, host: fixture.nativeElement as HTMLElement, sent };
    }

    const text = (element: Element | null): string => (element?.textContent ?? '').replace(/\s+/g, ' ').trim();

    function confirmationDialog(): HTMLElement | null {
        return TestBed.inject(OverlayContainer).getContainerElement().querySelector<HTMLElement>('[role="dialog"]');
    }

    async function settle(fixture: ComponentFixture<SurfaceCardComponent>): Promise<void> {
        fixture.detectChanges();
        await fixture.whenStable();
    }

    /** The ✕ of the row `name`, whether it is told as removing or as resetting the row. */
    function removeButton(host: HTMLElement, name: string): HTMLButtonElement {
        const button = host.querySelector<HTMLButtonElement>(
            `button[aria-label^="Remove ${name}"], button[aria-label^="Reset ${name}"]`
        );
        if (!button) throw new Error(`no ✕ on ${name}`);
        return button;
    }

    it('tells that the surface gives the agent no files when it has no file rows', () => {
        const { host } = renderFiles([]);

        expect(text(host)).toContain('No files yet. This surface gives the agent no files.');
    });

    it('resets a row inside a folder only after the user confirms what the surface itself takes from the folder', async () => {
        // theory.txt is closed by its own row; without it, general_folder/ decides it again.
        const { fixture, host, sent } = renderFiles([FOLDER_ROW, storageItem(31)]);

        removeButton(host, 'theory.txt').click();
        await settle(fixture);

        const dialog = confirmationDialog();
        expect(text(dialog)).toContain('Reset theory.txt to general_folder/?');
        expect(text(dialog)).toContain('theory.txt will take View from general_folder/ in this surface.');
        // The card autosaves: nothing is sent while the question is open, nor after Cancel.
        expect(sent).toEqual([]);

        dialog?.querySelector<HTMLElement>('[data-test="confirm-dialog-cancel-button"]')?.click();
        await settle(fixture);
        expect(sent).toEqual([]);

        removeButton(host, 'theory.txt').click();
        await settle(fixture);
        confirmationDialog()?.querySelector<HTMLElement>('[data-test="confirm-dialog-confirm-button"]')?.click();
        await settle(fixture);

        expect(sent).toEqual([{ storage_items: [FOLDER_ROW] }]);
    });

    it('removes a row inside a folder at once when the folder gives the same (List does nothing on a file)', async () => {
        const { fixture, host, sent } = renderFiles([FOLDER_ROW, storageItem(31, { can_view: 'allow' })]);

        removeButton(host, 'theory.txt').click();
        await settle(fixture);

        expect(confirmationDialog()).toBeNull();
        expect(sent).toEqual([{ storage_items: [FOLDER_ROW] }]);
    });

    it('resets a row that only clears its own deny after the user confirms what the surface no longer denies', async () => {
        // The folder row gives no View; theory.txt's own row denies View, which the reader holds there.
        const listOnlyFolder = storageItem(30, { can_list: 'allow' });
        const { fixture, host, sent } = renderFiles([listOnlyFolder, storageItem(31, { can_view: 'deny' })]);

        removeButton(host, 'theory.txt').click();
        await settle(fixture);

        expect(text(confirmationDialog())).toContain('theory.txt will no longer deny View in this surface.');
        expect(sent).toEqual([]);

        confirmationDialog()?.querySelector<HTMLElement>('[data-test="confirm-dialog-confirm-button"]')?.click();
        await settle(fixture);

        expect(sent).toEqual([{ storage_items: [listOnlyFolder] }]);
    });

    it('greys a deny the reader could not clear, and clicking it sends nothing', () => {
        // Clearing the deny would give Edit on theory.txt; the reader holds View only there.
        const { host, sent } = renderFiles([FOLDER_ROW, storageItem(31, { can_view: 'allow', can_edit: 'deny' })]);
        const edit = host.querySelector<HTMLButtonElement>('.perm-cell[aria-label^="theory.txt, Edit: deny"]');

        expect(edit?.classList).toContain('perm-cell--greyed');
        edit?.click();

        expect(sent).toEqual([]);
    });

    it('"Remove all files" keeps a row holding a deny the reader could not clear, and drops the others', async () => {
        // Dropping theory.txt's row would clear its Edit deny, which gives Edit; the reader holds View only there.
        const deniedRow = storageItem(31, { can_view: 'allow', can_edit: 'deny' });
        const { fixture, host, sent } = renderFiles([FOLDER_ROW, deniedRow]);

        host.querySelector<HTMLButtonElement>('[aria-label^="Remove all files"]')?.click();
        await settle(fixture);
        confirmationDialog()?.querySelector<HTMLElement>('[data-test="confirm-dialog-confirm-button"]')?.click();
        await settle(fixture);

        expect(sent).toEqual([{ storage_items: [deniedRow] }]);
    });
});

describe('SurfaceCardComponent places', () => {
    type PlaceAction = 'check Chat' | 'uncheck Chat' | 'detach from Chat';

    it.each<{
        voice: string;
        isRealtimeEnabled: boolean;
        stored: AgentSurfacePlace[];
        action: PlaceAction;
        sent: AgentSurfacePlace[][];
        detached: boolean;
    }>([
        {
            voice: 'off',
            isRealtimeEnabled: false,
            stored: ['flow', 'realtime'],
            action: 'check Chat',
            sent: [['chat', 'flow', 'realtime']],
            detached: false,
        },
        {
            voice: 'on',
            isRealtimeEnabled: true,
            stored: ['flow', 'realtime'],
            action: 'check Chat',
            sent: [['chat', 'flow', 'realtime']],
            detached: false,
        },
        {
            voice: 'off',
            isRealtimeEnabled: false,
            stored: ['flow', 'chat', 'realtime'],
            action: 'uncheck Chat',
            sent: [['flow', 'realtime']],
            detached: false,
        },
        {
            voice: 'off',
            isRealtimeEnabled: false,
            stored: ['chat', 'realtime'],
            action: 'uncheck Chat',
            sent: [],
            detached: false,
        },
        {
            voice: 'on',
            isRealtimeEnabled: true,
            stored: ['chat', 'realtime'],
            action: 'uncheck Chat',
            sent: [['realtime']],
            detached: false,
        },
        {
            voice: 'off',
            isRealtimeEnabled: false,
            stored: ['chat', 'realtime'],
            action: 'detach from Chat',
            sent: [],
            detached: true,
        },
    ])(
        'with voice $voice and places $stored, $action sends $sent (detached: $detached)',
        ({ isRealtimeEnabled, stored, action, sent, detached }) => {
            const { fixture, host, overlay } = renderMenu({
                canWrite: true,
                isShared: true,
                readOnly: true,
                surfacePlaces: stored,
                currentPlace: 'chat',
                isRealtimeEnabled,
            });
            const placesSent: AgentSurfacePlace[][] = [];
            let detachCount = 0;
            fixture.componentInstance.placesChange.subscribe((places) => placesSent.push(places));
            fixture.componentInstance.detach.subscribe(() => detachCount++);

            if (action === 'detach from Chat') {
                host.querySelector<HTMLElement>('[aria-label="Detach from this place"]')!.click();
            } else {
                openMenu(fixture);
                expect(overlay.querySelector('input[aria-label="Realtime"]') !== null).toBe(isRealtimeEnabled);
                overlay.querySelector<HTMLInputElement>('input[aria-label="Chat"]')!.click();
            }

            expect(placesSent.map((places) => [...places].sort())).toEqual(sent);
            expect(detachCount).toBe(detached ? 1 : 0);
        }
    );
});

describe('SurfaceCardComponent tool connections', () => {
    const PRODUCTION: SurfacePythonTool = {
        id: 7,
        python_tool: 4,
        mode: 'allow',
        name: 'production',
        description: 'Read production.',
        settings: { db_uri: 'epicstaff_secret(prod_db)' },
    };
    const STAGING: SurfacePythonTool = { ...PRODUCTION, id: 8, name: 'staging', settings: { db_uri: 'postgres://x' } };

    function renderWith(pythonTools: SurfacePythonTool[]): ComponentFixture<SurfaceCardComponent> {
        const fixture = render('', { warning: vi.fn() });
        fixture.componentRef.setInput('surface', { ...SURFACE, id: 6, python_tools: pythonTools, mcp_tools: [] });
        fixture.detectChanges();
        return fixture;
    }

    it('sends every connection of a tool back with its id, name, description and settings', () => {
        const card = renderWith([PRODUCTION, STAGING]).componentInstance;

        expect(card.buildCreateRequest('copy').python_tools).toEqual([PRODUCTION, STAGING]);
    });

    const EDITED: SurfacePythonTool = { ...STAGING, name: 'staging-eu', settings: { db_uri: 'postgres://eu' } };

    it.each([
        { closedWith: 'the saved connection', result: EDITED, kept: [PRODUCTION, EDITED] },
        { closedWith: 'nothing', result: undefined, kept: [PRODUCTION, STAGING] },
    ])('opens a connection in its dialog and keeps what it is closed with: $closedWith', ({ result, kept }) => {
        const fixture = renderWith([PRODUCTION, STAGING]);
        const open = vi.fn().mockReturnValue({ closed: of(result) });
        Object.assign(TestBed.inject(Dialog), { open });

        fixture.componentInstance.openConnection(DATABASE_TOOL, 1);

        expect(open.mock.calls[0][1].data).toEqual({ tool: DATABASE_TOOL, connection: STAGING, readOnly: false });
        expect(fixture.componentInstance.buildCreateRequest('copy').python_tools).toEqual(kept);
    });

    it.each([
        { existing: 'a named connection', connections: [PRODUCTION], names: ['production', 'Database Search 2'] },
        {
            existing: 'an unnamed connection',
            connections: [{ ...PRODUCTION, name: '' }],
            names: ['Database Search 1', 'Database Search 2'],
        },
    ])('numbers a connection added next to $existing, so the agent can tell them apart', ({ connections, names }) => {
        const card = renderWith(connections).componentInstance;

        card.addConnection(DATABASE_TOOL);

        expect(card.buildCreateRequest('copy').python_tools?.map((connection) => connection.name)).toEqual(names);
    });

    it('holds a newly selected tool back until its required setting is filled in', () => {
        const fixture = renderWith([]);
        const card = fixture.componentInstance;
        const sent = vi.fn();
        card.surfaceChange.subscribe(sent);

        card.onToolsChange(['python:4']);

        expect(sent).not.toHaveBeenCalled();

        card.updateConnection(4, 0, { ...card.connectionsOf(4)[0], settings: { db_uri: 'postgres://x' } });

        expect(sent).toHaveBeenCalledWith({
            python_tools: [
                {
                    python_tool: 4,
                    mode: 'allow',
                    name: 'Database Search 1',
                    description: '',
                    settings: { db_uri: 'postgres://x' },
                },
            ],
            mcp_tools: [],
        });
    });

    it('refuses to save the surface while a required setting is missing', () => {
        const warning = vi.fn();
        const fixture = render('', { warning });
        fixture.componentRef.setInput('surface', { ...SURFACE, python_tools: [], mcp_tools: [] });
        fixture.detectChanges();
        const card = fixture.componentInstance;
        card.onToolsChange(['python:4']);

        expect(card.refuseIfConnectionsIncomplete()).toBe(true);
        expect(warning).toHaveBeenCalled();
    });

    it('collapses the connections of a denied tool into one row with nothing to configure', () => {
        const card = renderWith([PRODUCTION, STAGING]).componentInstance;

        card.toggleToolMode('python:4');

        expect(card.buildCreateRequest('copy').python_tools).toEqual([
            { id: 7, python_tool: 4, mode: 'deny', name: '', description: '', settings: {} },
        ]);
    });
});

describe('SurfaceCardComponent references the user cannot see', () => {
    /** A python tool and a collection the reader can't see: missing from the lists, named by the surface. */
    const WITH_HIDDEN: Surface = {
        ...DETAILS_SURFACE,
        python_tools: [
            {
                id: 11,
                python_tool: 40,
                mode: 'allow',
                name: 'payroll',
                description: '',
                settings: {},
                reference_names: { python_tool: 'Payroll export' },
            },
        ],
        mcp_tools: [{ mcp_tool: 3, mode: 'allow', reference_names: { mcp_tool: 'Web search' } }],
        knowledge: [
            {
                collection: 9,
                naive_search_config: { search_limit: 3, similarity_threshold: 0.2 },
                reference_names: { collection: 'HR handbook' },
            },
        ],
    };

    /** `listsLoaded: false` is a catalog reload: the lists still on screen, their loaded flags reset. */
    function renderWithHidden(listsLoaded = true): {
        fixture: ComponentFixture<SurfaceCardComponent>;
        sent: PartialUpdateSurfaceRequest[];
    } {
        TestBed.configureTestingModule({
            providers: [
                { provide: PermissionsService, useValue: { can: () => true, canAny: () => true } },
                {
                    provide: SurfaceCatalogsStore,
                    useValue: {
                        pythonTools: signal([]),
                        mcpTools: signal([{ id: 3, name: 'Web search', description: '', kind: 'mcp' }]),
                        collections: signal([{ id: 1, name: 'Product docs' }]),
                        pythonToolsLoaded: signal(listsLoaded),
                        mcpToolsLoaded: signal(listsLoaded),
                        collectionsLoaded: signal(listsLoaded),
                        storageTree: signal([]),
                        storageFileMeta: signal(new Map()),
                        loadPythonTools: () => EMPTY,
                        loadMcpTools: () => EMPTY,
                        loadCollections: () => EMPTY,
                        loadStorageTree: () => EMPTY,
                    },
                },
                { provide: StorageApiService, useValue: {} },
                { provide: CollectionsStorageService, useValue: {} },
                { provide: ToastService, useValue: {} },
                { provide: ConfirmationDialogService, useValue: { confirm: () => of(true) } },
            ],
        });
        const fixture = TestBed.createComponent(SurfaceCardComponent);
        fixture.componentRef.setInput('surface', WITH_HIDDEN);
        fixture.componentRef.setInput('hideHeader', true);
        fixture.componentRef.setInput('activeTab', ResourceCode.Tools);
        fixture.detectChanges();
        const sent: PartialUpdateSurfaceRequest[] = [];
        fixture.componentInstance.surfaceChange.subscribe((patch) => sent.push(patch));
        return { fixture, sent };
    }

    function rowOf(host: HTMLElement, name: string): HTMLElement | undefined {
        return Array.from(host.querySelectorAll<HTMLElement>('.res-row')).find((row) =>
            row.textContent?.includes(name)
        );
    }

    it('shows a hidden tool by name with a lock and no way to remove it', () => {
        const host = renderWithHidden().fixture.nativeElement as HTMLElement;

        const row = rowOf(host, 'Payroll export')!;
        expect(row.querySelector(`[aria-label="You don't have access to this tool"]`)).not.toBeNull();
        expect(row.querySelector('[aria-label^="Remove"]')).toBeNull();
    });

    const SENT_PAYROLL = {
        id: 11,
        python_tool: 40,
        mode: 'allow',
        name: 'payroll',
        description: '',
        settings: {},
    };

    it('keeps a hidden tool in what a draft or inline surface saves', () => {
        const card = renderWithHidden().fixture.componentInstance;

        expect(card.buildCreateRequest('Research').python_tools).toEqual([SENT_PAYROLL]);
    });

    it.each([
        ['the lists are loaded', true],
        ['the lists are being reloaded', false],
    ])('keeps a hidden tool on "Remove all tools" while %s', (_case, listsLoaded) => {
        const { fixture, sent } = renderWithHidden(listsLoaded);

        (fixture.nativeElement as HTMLElement)
            .querySelector<HTMLButtonElement>('[aria-label="Remove all tools"]')!
            .click();

        expect(sent).toEqual([{ python_tools: [SENT_PAYROLL], mcp_tools: [] }]);
    });

    it('keeps a hidden collection on a picker change while the lists are being reloaded', () => {
        const { fixture, sent } = renderWithHidden(false);

        fixture.componentInstance.onCollectionsChange([]);

        expect(sent.at(-1)?.knowledge?.map((item) => item.collection)).toEqual([9]);
    });

    it('keeps a hidden collection when the picked collections change, and never offers it', () => {
        const { fixture, sent } = renderWithHidden();
        const card = fixture.componentInstance;
        card.selectTab(ResourceCode.KnowledgeSources);
        fixture.detectChanges();

        expect(card.collectionItems().map((item) => item.name)).toEqual(['Product docs']);
        expect(
            rowOf(fixture.nativeElement, 'HR handbook')?.querySelector(
                `[aria-label="You don't have access to this knowledge collection"]`
            )
        ).not.toBeNull();

        card.onCollectionsChange([]);

        expect(sent.at(-1)?.knowledge?.map((item) => item.collection)).toEqual([9]);
    });
});

// A shared surface shown under an agent is read-only, yet takes dropped tools from a user who may update surfaces
// (`acceptDrops`).
describe('SurfaceCardComponent tool dropped from the explorer', () => {
    const DROPPED_TOOL: SurfaceToolOption = { ...DATABASE_TOOL, id: 8, name: 'Web Fetch', settingVariables: [] };

    it.each([
        { card: 'an editable card', readOnly: false, acceptDrops: false, added: true },
        { card: 'a read-only card that accepts drops', readOnly: true, acceptDrops: true, added: true },
        { card: 'a read-only card', readOnly: true, acceptDrops: false, added: false },
    ])('on $card: added $added', ({ readOnly, acceptDrops, added }) => {
        const { fixture, host } = renderMenu({
            canWrite: true,
            readOnly,
            catalogs: {
                pythonTools: signal([DROPPED_TOOL]),
                loadPythonTools: () => of([DROPPED_TOOL]),
                loadMcpTools: () => of([]),
            },
        });
        fixture.componentRef.setInput('acceptDrops', acceptDrops);
        fixture.detectChanges();
        const sent: PartialUpdateSurfaceRequest[] = [];
        fixture.componentInstance.surfaceChange.subscribe((change) => sent.push(change));
        TestBed.inject(ToolDragService).start({
            kind: 'custom',
            id: 8,
            name: 'Web Fetch',
            description: '',
            builtIn: true,
        });

        host.querySelector('.surface-card')!.dispatchEvent(new Event('drop', { bubbles: true, cancelable: true }));

        expect(
            sent.flatMap((change) => change.python_tools ?? []).map((tool) => [tool.python_tool, tool.mode])
        ).toEqual(added ? [[8, 'allow']] : []);
    });
});
