import { Dialog } from '@angular/cdk/dialog';
import { OverlayContainer } from '@angular/cdk/overlay';
import { Component, getDebugNode, signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { MatTooltip } from '@angular/material/tooltip';
import { By } from '@angular/platform-browser';
import { AuthorshipDetailsDialogService, ConfirmationDialogService } from '@shared/components';
import { ResourceCode } from '@shared/models';
import { EMPTY, of } from 'rxjs';

import { PermissionsService } from '../../../../../../../../services/auth/permissions.service';
import { ToastService } from '../../../../../../../../services/notifications';
import { StorageApiService } from '../../../../../../../files/services/storage-api.service';
import { StorageDragService } from '../../../../../../../files/services/storage-drag.service';
import { CollectionsStorageService } from '../../../../../../../knowledge-sources/services/collections-storage.service';
import {
    PartialUpdateSurfaceRequest,
    Surface,
    SurfacePythonTool,
    SurfaceStorageItem,
} from '../../../../../../models/surface.model';
import { SurfaceToolOption } from '../../../../../../models/surface-card.model';
import { SurfaceCatalogsStore } from '../../../../../../services/surface-catalogs-store.service';
import { SurfaceCardComponent } from './surface-card.component';
import { SurfaceKnowledgeAdvancedComponent } from './surface-knowledge-advanced/surface-knowledge-advanced.component';

const SURFACE: Surface = {
    id: 5,
    org: 1,
    name: 'Research',
    instructions: '',
    owner_agent: null,
    group: null,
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
            { provide: StorageDragService, useValue: { isDragging: signal(false) } },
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

    it('adds a newly selected tool as allow', () => {
        const card = render().componentInstance;
        card.selectedToolKeys.update((keys) => new Set([...keys, 'mcp:9']));

        expect(card.buildCreateRequest('Research copy').mcp_tools).toContainEqual({ mcp_tool: 9, mode: 'allow' });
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
    function renderWithInvalidKnowledge(): {
        card: SurfaceCardComponent;
        advanced: KnowledgeAdvancedStubComponent;
        warning: ReturnType<typeof vi.fn>;
    } {
        const warning = vi.fn();
        const fixture = render('<app-surface-knowledge-advanced />', { warning });
        const advanced: KnowledgeAdvancedStubComponent = fixture.debugElement.query(
            By.directive(KnowledgeAdvancedStubComponent)
        ).componentInstance;
        const card = fixture.componentInstance;
        card.collectionAdvancedOpen.set(true);
        card.activeTab.set(ResourceCode.KnowledgeSources);
        card.expanded.set(true);
        advanced.invalidConfig.set(true);
        return { card, advanced, warning };
    }

    it('keeps the advanced settings open and warns instead of dropping the invalid edit', () => {
        const { card, advanced, warning } = renderWithInvalidKnowledge();

        card.toggleCollectionAdvanced();

        expect(advanced.flush).toHaveBeenCalled();
        expect(card.collectionAdvancedOpen()).toBe(true);
        expect(card.knowledgeInvalid()).toBe(true);
        expect(warning).toHaveBeenCalledTimes(1);
    });

    it('refuses to leave the knowledge tab or collapse the card while the settings are invalid', () => {
        const { card } = renderWithInvalidKnowledge();

        card.selectTab(ResourceCode.Tools);
        card.toggleExpand();

        expect(card.activeTab()).toBe(ResourceCode.KnowledgeSources);
        expect(card.expanded()).toBe(true);
    });

    it('collapses normally once the settings are valid', () => {
        const { card, advanced, warning } = renderWithInvalidKnowledge();
        advanced.invalidConfig.set(false);

        card.toggleCollectionAdvanced();

        expect(card.collectionAdvancedOpen()).toBe(false);
        expect(warning).not.toHaveBeenCalled();
    });
});

const DETAILS_SURFACE: Surface = {
    id: 5,
    org: 1,
    name: 'Surface_1',
    instructions: '',
    owner_agent: null,
    group: null,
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
                },
            },
            { provide: StorageDragService, useValue: { isDragging: signal(false) } },
            { provide: StorageApiService, useValue: {} },
            { provide: CollectionsStorageService, useValue: {} },
            { provide: ToastService, useValue: {} },
            { provide: ConfirmationDialogService, useValue: {} },
        ],
    });
    const fixture = TestBed.createComponent(SurfaceCardComponent);
    fixture.componentRef.setInput('surface', DETAILS_SURFACE);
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

function viewDetailsItem(overlay: HTMLElement): HTMLButtonElement | null {
    return (
        Array.from(overlay.querySelectorAll<HTMLButtonElement>('.surface-card__menu-item')).find(
            (item) => item.textContent?.trim() === 'View details'
        ) ?? null
    );
}

describe('SurfaceCardComponent "View usage" action', () => {
    const usedByButton = (host: HTMLElement): HTMLButtonElement | null => host.querySelector('.surface-card__used-by');

    it('asks for the usage without expanding or collapsing the card', () => {
        const { fixture, host } = renderMenu({ canWrite: true });
        const requested = vi.fn();
        fixture.componentInstance.openUsage.subscribe(requested);
        const expandedBefore = fixture.componentInstance.expanded();

        usedByButton(host)!.click();

        expect(requested).toHaveBeenCalledTimes(1);
        expect(fixture.componentInstance.expanded()).toBe(expandedBefore);
    });

    it('is offered on a shared surface as well', () => {
        const { host } = renderMenu({ canWrite: true, isShared: true });

        expect(usedByButton(host)?.textContent).toContain('View usage');
    });

    it('is hidden without permission to read surfaces', () => {
        const { host } = renderMenu({ canWrite: false });

        expect(usedByButton(host)).toBeNull();
    });

    it('is hidden when the host turns the usage entry off', () => {
        const { fixture, host } = renderMenu({ canWrite: true });
        fixture.componentRef.setInput('showUsage', false);
        fixture.detectChanges();

        expect(usedByButton(host)).toBeNull();
    });

    it('is hidden while the surface is still being created', () => {
        const { fixture, host } = renderMenu({ canWrite: true });
        fixture.componentRef.setInput('isCreating', true);
        fixture.detectChanges();

        expect(usedByButton(host)).toBeNull();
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

describe('SurfaceCardComponent more menu "View details"', () => {
    it('follows Duplicate on a shared surface opened from Shared Surfaces', () => {
        const { fixture, overlay } = renderMenu({ canWrite: true, isShared: true, showMeta: true });

        openMenu(fixture);

        expect(menuItemLabels(overlay)).toEqual(['Duplicate', 'View details']);
        expect(overlay.querySelector('.surface-card__places')).toBeNull();
    });

    it('follows the agent-specific actions on a surface owned by an agent', () => {
        const { fixture, overlay } = renderMenu({ canWrite: true });

        openMenu(fixture);

        expect(menuItemLabels(overlay)).toEqual(['Duplicate', 'Make shared', 'View details']);
        expect(overlay.querySelector('.surface-card__places')).toBeNull();
    });

    it('sits between the actions and the place checkboxes on a shared surface shown under an agent', () => {
        const { fixture, overlay } = renderMenu({ canWrite: true, isShared: true, readOnly: true });

        openMenu(fixture);

        expect(menuItemLabels(overlay)).toEqual(['Make agent-specific copy', 'View details']);
        const places = overlay.querySelector('.surface-card__places');
        expect(places).not.toBeNull();
        expect(viewDetailsItem(overlay)!.compareDocumentPosition(places!) & Node.DOCUMENT_POSITION_FOLLOWING).toBe(
            Node.DOCUMENT_POSITION_FOLLOWING
        );
    });

    it('is offered to a user who can only read surfaces, as the only item', () => {
        const { fixture, host, overlay } = renderMenu({
            canWrite: false,
            isShared: true,
            showMeta: true,
            readOnly: true,
        });

        expect(moreButton(host)).not.toBeNull();
        openMenu(fixture);

        expect(menuItemLabels(overlay)).toEqual(['View details']);
    });

    it('opens "Surface Details" for the surface, to close back to the trigger, and closes the menu', () => {
        const { fixture, host, overlay } = renderMenu({ canWrite: true, isShared: true, showMeta: true });
        const open = vi
            .spyOn(TestBed.inject(AuthorshipDetailsDialogService), 'open')
            .mockReturnValue({} as ReturnType<AuthorshipDetailsDialogService['open']>);

        openMenu(fixture);
        viewDetailsItem(overlay)!.click();
        fixture.detectChanges();

        expect(open).toHaveBeenCalledWith('Surface Details', DETAILS_SURFACE, moreButton(host));
        expect(viewDetailsItem(overlay)).toBeNull();
    });

    it('returns focus to the trigger once the details dialog closes, not to the destroyed menu item', () => {
        const { fixture, host, overlay } = renderMenu({ canWrite: true, isShared: true, showMeta: true });
        const dialog = TestBed.inject(Dialog);
        const trigger = moreButton(host)!;

        openMenu(fixture);
        viewDetailsItem(overlay)!.focus();
        viewDetailsItem(overlay)!.click();
        fixture.detectChanges();
        expect(dialog.openDialogs).toHaveLength(1);

        dialog.openDialogs[0].close();
        fixture.detectChanges();

        expect(dialog.openDialogs).toHaveLength(0);
        expect(document.activeElement).toBe(trigger);
    });
});

describe('SurfaceCardComponent file permissions table', () => {
    function renderFiles(readOnly: boolean): HTMLElement {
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
                            { id: 7, name: 'report.pdf', path: 'docs/report.pdf', type: 'file', children: null },
                        ]),
                        storageFileMeta: signal(new Map()),
                    },
                },
                { provide: StorageDragService, useValue: { isDragging: signal(false) } },
                { provide: StorageApiService, useValue: {} },
                { provide: CollectionsStorageService, useValue: {} },
                { provide: ToastService, useValue: {} },
                { provide: ConfirmationDialogService, useValue: {} },
            ],
        });
        const fixture = TestBed.createComponent(SurfaceCardComponent);
        fixture.componentRef.setInput('surface', {
            ...DETAILS_SURFACE,
            storage_items: [
                { storage_file: 7, can_list: 'allow', can_view: 'deny', can_edit: 'unset', can_delete: 'unset' },
            ],
        });
        fixture.componentRef.setInput('hideHeader', true);
        fixture.componentRef.setInput('readOnly', readOnly);
        fixture.componentRef.setInput('activeTab', ResourceCode.Files);
        fixture.detectChanges();
        return fixture.nativeElement as HTMLElement;
    }

    it('names the file, the column and the state on every permission cell', () => {
        const host = renderFiles(false);

        const labels = Array.from(host.querySelectorAll('.perm-cell')).map((cell) => cell.getAttribute('aria-label'));

        expect(labels).toEqual([
            'report.pdf, List: allow',
            'report.pdf, View: deny',
            'report.pdf, Edit: unset',
            'report.pdf, Delete: unset',
        ]);
    });

    it('keeps the icon-only column labels hoverable when the card is read-only', () => {
        const host = renderFiles(true);
        const button = host.querySelector<HTMLButtonElement>('[aria-label="View for all files: deny"]')!;
        expect(button.disabled).toBe(true);
        const tooltipHost = button.parentElement!;
        const tooltip = getDebugNode(tooltipHost)!.injector.get(MatTooltip);
        const show = vi.spyOn(tooltip, 'show');

        tooltipHost.dispatchEvent(new MouseEvent('mouseenter'));

        expect(tooltip.message).toBe('View for all files: deny');
        expect(show).toHaveBeenCalled();
        expect(getComputedStyle(button).pointerEvents).toBe('none');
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
                { provide: StorageDragService, useValue: { isDragging: signal(false) } },
                { provide: CollectionsStorageService, useValue: {} },
                { provide: ToastService, useValue: {} },
                { provide: ConfirmationDialogService, useValue: { confirm: () => of(true) } },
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
            .querySelector<HTMLButtonElement>('[aria-label="Remove all files"]')
            ?.click();

        expect(sent).toEqual([{ storage_items: [hidden] }]);
    });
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

    it('opens a connection in its dialog and keeps what was saved there', () => {
        const fixture = renderWith([PRODUCTION, STAGING]);
        const edited: SurfacePythonTool = { ...STAGING, name: 'staging-eu', settings: { db_uri: 'postgres://eu' } };
        const open = vi.fn().mockReturnValue({ closed: of(edited) });
        Object.assign(TestBed.inject(Dialog), { open });

        fixture.componentInstance.openConnection(DATABASE_TOOL, 1);

        expect(open.mock.calls[0][1].data).toEqual({ tool: DATABASE_TOOL, connection: STAGING, readOnly: false });
        expect(fixture.componentInstance.connectionsOf(4)).toEqual([PRODUCTION, edited]);
    });

    it('leaves the connection as it was when its dialog is closed without saving', () => {
        const fixture = renderWith([PRODUCTION, STAGING]);
        Object.assign(TestBed.inject(Dialog), { open: vi.fn().mockReturnValue({ closed: of(undefined) }) });

        fixture.componentInstance.openConnection(DATABASE_TOOL, 1);

        expect(fixture.componentInstance.connectionsOf(4)).toEqual([PRODUCTION, STAGING]);
    });

    it('names an added connection so the agent can tell it from the others', () => {
        const card = renderWith([PRODUCTION]).componentInstance;

        card.addConnection(DATABASE_TOOL);

        const added = card.buildCreateRequest('copy').python_tools?.[1];
        expect(added).toEqual({
            python_tool: 4,
            mode: 'allow',
            name: 'Database Search 2',
            description: '',
            settings: {},
        });
    });

    it('holds a newly selected tool back until its required setting is filled in', () => {
        const fixture = renderWith([]);
        const card = fixture.componentInstance;
        const sent = vi.fn();
        card.surfaceChange.subscribe(sent);

        card.onToolsChange(['python:4']);

        expect(card.connectionsIncomplete()).toBe(true);
        expect(card.connectionsShown(DATABASE_TOOL)).toBe(true);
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

    it('keeps a tool opened for a missing setting open once the setting is filled in', () => {
        const card = renderWith([]).componentInstance;
        card.onToolsChange(['python:4']);
        TestBed.flushEffects();

        card.updateConnection(4, 0, { ...card.connectionsOf(4)[0], settings: { db_uri: 'postgres://x' } });
        TestBed.flushEffects();

        expect(card.connectionsIncomplete()).toBe(false);
        expect(card.connectionsShown(DATABASE_TOOL)).toBe(true);
    });

    it('numbers an unnamed connection when the tool is connected once more', () => {
        const card = renderWith([{ ...PRODUCTION, name: '' }]).componentInstance;

        card.addConnection(DATABASE_TOOL);

        expect(card.connectionsOf(4).map((connection) => connection.name)).toEqual([
            'Database Search 1',
            'Database Search 2',
        ]);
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
                { provide: StorageDragService, useValue: { isDragging: signal(false) } },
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
