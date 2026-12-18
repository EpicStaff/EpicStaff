import { Dialog } from '@angular/cdk/dialog';
import { provideHttpClient } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { NO_ERRORS_SCHEMA } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { MatTooltipModule } from '@angular/material/tooltip';
import { FFlowModule, FZoomDirective } from '@foblex/flow';
import { HasPermissionDirective } from '@shared/directives';
import { ActionCode, NodeType, ResourceCode } from '@shared/models';
import { of } from 'rxjs';

import { PLATFORM_IS_MAC } from '../../core/services/platform-is-mac.token';
import { SelectStorageFilesDialogComponent } from '../../features/files/components/select-storage-files-dialog/select-storage-files-dialog.component';
import { ToastService } from '../../services/notifications';
import { provideLoadedExecutionTimeoutLimits } from '../../shared/services/execution-timeout-limits/execution-timeout-limits.testing';
import { FlowExportImportButtonComponent } from '../components/flow-export-import-button/flow-export-import-button.component';
import { FlowFilesButtonComponent } from '../components/flow-files-button/flow-files-button.component';
import { FlowShortcutsButtonComponent } from '../components/flow-shortcuts-button/flow-shortcuts-button.component';
import { generatePortsForNode } from '../core/helpers/helpers';
import { NodeModel } from '../core/models/node.model';
import { FLOW_EDITOR_PREVIEW } from '../core/providers/flow-editor-preview.token';
import { FlowService } from '../services/flow.service';
import { NodeAuthorshipStore } from '../services/node-authorship.store';
import { VersionPreviewNodeAuthorshipStore } from '../services/version-preview-node-authorship.store';
import { createStartNode } from '../utils/load';
import { FLOW_ACTIONS_WITH_USE, grantPermissions } from '../utils/testing/permissions.fixture';
import { FlowGraphComponent } from './flow-graph.component';

/**
 * The toolbar keys that change the flow, export it or open its files, pressed the way a user presses them, against
 * the real toolbar template, Foblex canvas and export/import and files buttons. Each must be refused to a user the
 * button is hidden from. Dialogs are a stub: what a key opens is read from what was asked of the dialog service.
 */

const FLOW_ID = 3;

const AUTO_ARRANGE = { code: 'KeyL', key: 'l', altKey: true };
const ADD_FILES = { code: 'KeyU', key: 'u', altKey: true };
const EXPORT_IMPORT = { code: 'KeyX', key: 'x', altKey: true };
const EXTRACT_SUBFLOW = { code: 'KeyG', key: 'g', altKey: true };

function pythonNode(id: string, position: { x: number; y: number }): NodeModel {
    return {
        id,
        backendId: null,
        type: NodeType.PYTHON,
        node_name: id,
        data: {},
        position,
        ports: generatePortsForNode(id, NodeType.PYTHON),
        size: { width: 200, height: 100 },
        input_map: {},
        output_variable_path: null,
    } as unknown as NodeModel;
}

interface MountOptions {
    readonly isPreview?: boolean;
    readonly flowActions?: ActionCode[];
    readonly fileActions?: ActionCode[];
}

describe('FlowGraphComponent canvas toolbar keys', () => {
    let fixture: ComponentFixture<FlowGraphComponent>;
    let flowService: FlowService;
    let dialog: { open: ReturnType<typeof vi.fn>; openDialogs: unknown[] };

    function mount(options: MountOptions): FlowGraphComponent {
        // jsdom has neither layout nor ResizeObserver; Foblex only needs the observer to exist.
        vi.stubGlobal(
            'ResizeObserver',
            class {
                observe(): void {}
                unobserve(): void {}
                disconnect(): void {}
            }
        );
        // Foblex warns that a canvas jsdom cannot lay out has zero height.
        vi.spyOn(console, 'warn').mockImplementation(() => undefined);
        vi.spyOn(console, 'error').mockImplementation(() => undefined);
        dialog = { open: vi.fn().mockReturnValue({ closed: of(undefined) }), openDialogs: [] };
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                provideLoadedExecutionTimeoutLimits(),
                { provide: Dialog, useValue: dialog },
                { provide: FLOW_EDITOR_PREVIEW, useValue: options.isPreview ?? false },
                { provide: PLATFORM_IS_MAC, useValue: false },
                ...(options.isPreview
                    ? [
                          VersionPreviewNodeAuthorshipStore,
                          { provide: NodeAuthorshipStore, useExisting: VersionPreviewNodeAuthorshipStore },
                      ]
                    : [NodeAuthorshipStore]),
            ],
        });
        // The editor's other children (nodes, side panel, node search…) render as unknown elements.
        TestBed.overrideComponent(FlowGraphComponent, {
            set: {
                imports: [
                    FFlowModule,
                    FZoomDirective,
                    MatTooltipModule,
                    HasPermissionDirective,
                    FlowExportImportButtonComponent,
                    FlowFilesButtonComponent,
                    FlowShortcutsButtonComponent,
                ],
                schemas: [NO_ERRORS_SCHEMA],
            },
        });
        grantPermissions({
            [ResourceCode.Flows]: options.flowActions ?? [...FLOW_ACTIONS_WITH_USE, ActionCode.Export],
            [ResourceCode.Files]: options.fileActions ?? [ActionCode.Read],
        });
        vi.spyOn(TestBed.inject(ToastService), 'info').mockImplementation(() => undefined);
        flowService = TestBed.inject(FlowService);
        fixture = TestBed.createComponent(FlowGraphComponent);
        fixture.componentRef.setInput('flowState', {
            nodes: [
                createStartNode(),
                pythonNode('python-1', { x: 600, y: 0 }),
                pythonNode('python-2', { x: 600, y: 300 }),
            ],
            connections: [],
        });
        fixture.componentRef.setInput('currentFlowId', FLOW_ID);
        fixture.componentRef.setInput('flowName', 'Support flow');
        fixture.detectChanges();
        return fixture.componentInstance;
    }

    function press(init: KeyboardEventInit): void {
        window.dispatchEvent(new KeyboardEvent('keydown', { bubbles: true, cancelable: true, ...init }));
        fixture.detectChanges();
    }

    function nodePosition(id: string): { x: number; y: number } | undefined {
        return flowService.nodes().find((node) => node.id === id)?.position;
    }

    function selectNodes(...nodeIds: string[]): void {
        fixture.debugElement
            .query((element) => element.name === 'f-flow')
            .triggerEventHandler('fSelectionChange', { nodeIds });
        fixture.detectChanges();
    }

    function exportMenuItems(): string[] {
        return [...document.querySelectorAll<HTMLButtonElement>('.action-dropdown-panel__item')].map(
            (item) => item.textContent?.trim() ?? ''
        );
    }

    afterEach(() => {
        fixture?.destroy();
        vi.useRealTimers();
        vi.unstubAllGlobals();
        vi.restoreAllMocks();
    });

    it.each([
        ['an editor', {}, true],
        ['a viewer', { flowActions: [ActionCode.Read] }, false],
        ['a version preview', { isPreview: true }, false],
    ])('Alt+L rearranges the nodes only for a user who may edit (%s)', (_who, options: MountOptions, moves) => {
        mount(options);
        vi.useFakeTimers();

        press(AUTO_ARRANGE);
        vi.advanceTimersByTime(1000);

        const moved =
            nodePosition('python-1')?.y !== 0 ||
            nodePosition('python-2')?.y !== 300 ||
            nodePosition('python-1')?.x !== 600;
        expect(moved).toBe(moves);
    });

    it.each([
        ['an editor', {}, [new Set(['python-1', 'python-2'])]],
        ['a version preview', { isPreview: true }, []],
    ])(
        'Alt+G extracts the selected nodes into a subflow only for a user who may edit (%s)',
        (_who, options: MountOptions, expected) => {
            const component = mount(options);
            const extracted: Set<string>[] = [];
            component.extractToSubflow.subscribe((ids) => extracted.push(ids));
            selectNodes('python-1', 'python-2');

            press(EXTRACT_SUBFLOW);

            expect(extracted).toEqual(expected);
        }
    );

    it.each([
        ['an editor who may export', {}, ['Export all as JSON', 'Import']],
        ['a viewer who may export', { flowActions: [ActionCode.Read, ActionCode.Export] }, ['Export all as JSON']],
        ['a viewer who may neither export nor import', { flowActions: [ActionCode.Read] }, []],
        ['a version preview', { isPreview: true }, []],
    ])('Alt+X offers only the export and import the user may do (%s)', (_who, options: MountOptions, expected) => {
        mount(options);

        press(EXPORT_IMPORT);
        TestBed.tick();

        expect(exportMenuItems()).toEqual(expected);
    });

    it.each([
        ['a user who may read files', {}, [{ flowId: FLOW_ID, flowName: 'Support flow' }]],
        ['a user without access to files', { fileActions: [] }, []],
        ['a version preview', { isPreview: true }, []],
    ])('Alt+U opens the files of this flow only for a user who may (%s)', (_who, options: MountOptions, expected) => {
        mount(options);

        press(ADD_FILES);

        expect(
            dialog.open.mock.calls
                .filter(([component]) => component === SelectStorageFilesDialogComponent)
                .map(([, config]) => (config as { data: unknown }).data)
        ).toEqual(expected);
    });
});
