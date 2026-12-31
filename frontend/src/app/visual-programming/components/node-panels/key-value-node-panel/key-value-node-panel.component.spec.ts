import { Dialog } from '@angular/cdk/dialog';
import { NgTemplateOutlet } from '@angular/common';
import { Component, CUSTOM_ELEMENTS_SCHEMA, forwardRef, input, signal, WritableSignal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { ControlValueAccessor, FormArray, NG_VALUE_ACCESSOR, ReactiveFormsModule } from '@angular/forms';
import { MatTooltip } from '@angular/material/tooltip';
import { By } from '@angular/platform-browser';
import { SelectDropdownComponent, SelectDropdownTriggerDirective } from '@shared/components';
import { ActionCode } from '@shared/models';
import { NEVER, Observable, of, Subject } from 'rxjs';

import { ApiGetRequest } from '../../../../core/models/api-request.model';
import {
    KeyValueTable,
    KeyValueTableEntryListItem,
} from '../../../../features/key-value-tables/models/key-value-table.model';
import { KeyValueTablesApiService } from '../../../../features/key-value-tables/services/key-value-tables-api.service';
import { KeyValueTablesStorageService } from '../../../../features/key-value-tables/services/key-value-tables-storage.service';
import { PermissionsService } from '../../../../services/auth/permissions.service';
import { ToastService } from '../../../../services/notifications';
import { hasValidKeyValueEntries } from '../../../core/helpers/key-value-node.helpers';
import { FlowModel } from '../../../core/models/flow.model';
import { GetKeyValueNodeRequest, KeyValueEntry, KeyValueMode } from '../../../core/models/key-value-node.model';
import { KeyValueNodeModel } from '../../../core/models/node.model';
import { FlowService } from '../../../services/flow.service';
import { FlowReadOnlyService } from '../../../services/flow-readonly.service';
import { KeyValueEntryDraftsService } from '../../../services/key-value-entry-drafts.service';
import { NodeAuthorshipStore } from '../../../services/node-authorship.store';
import { SidePanelService } from '../../../services/side-panel.service';
import { mapKeyValueNodeToModel } from '../../../utils/load/nodes/key-value-node.mapper';
import { getNodeDiff } from '../../../utils/save/diff';
import { DiffFieldMarkComponent } from '../../diff-field-mark/diff-field-mark.component';
import { KeyValueNodePanelComponent } from './key-value-node-panel.component';

const ALL_ACTIONS = [ActionCode.Create, ActionCode.Read, ActionCode.Update, ActionCode.Delete];

const DTO: GetKeyValueNodeRequest = {
    id: 12,
    uuid: '00000000-0000-4000-8000-000000000012',
    graph: 1,
    node_number: 1,
    node_name: 'Key-Value',
    key_value_table: 3,
    mode: 'read',
    entries: [
        { key: 'profile', value: 'variables.user' },
        { key: 'plan', value: 'variables.plan' },
    ],
    input_map: {},
    output_variable_path: 'variables.saved',
    metadata: {},
    created_at: '2026-01-01T00:00:00Z',
    created_by: null,
    last_edited_by: null,
    last_edited_at: null,
};

// Stands in for the form-bound shared controls so the real template renders without their dependencies.
@Component({
    selector: 'app-select, app-custom-input',
    template: '',
    providers: [{ provide: NG_VALUE_ACCESSOR, useExisting: forwardRef(() => FormControlStubComponent), multi: true }],
})
class FormControlStubComponent implements ControlValueAccessor {
    /** What the Mode select is offered. */
    readonly items = input<{ name: string }[]>([]);
    writeValue(): void {}
    registerOnChange(): void {}
    registerOnTouched(): void {}
}

function nodeWith(mode: KeyValueMode, entries: KeyValueEntry[]): KeyValueNodeModel {
    return mapKeyValueNodeToModel({ ...DTO, mode, entries });
}

function entriesOf(panel: KeyValueNodePanelComponent): FormArray {
    return panel.form.get('entries') as FormArray;
}

function openPanel(node: KeyValueNodeModel): ComponentFixture<KeyValueNodePanelComponent> {
    const fixture = TestBed.createComponent(KeyValueNodePanelComponent);
    fixture.componentRef.setInput('node', node);
    fixture.detectChanges();
    return fixture;
}

function createPanel(
    node: KeyValueNodeModel,
    {
        renderTemplate = false,
        actions = ALL_ACTIONS,
        tables = [],
        createdTable = NEVER,
        getEntries = () => NEVER,
        initialState = {},
        readOnly = false,
    }: {
        renderTemplate?: boolean;
        /** What the user may do on Key-Value Tables; everything by default. */
        actions?: ActionCode[];
        tables?: KeyValueTable[];
        /** What the create-table dialog closes with. */
        createdTable?: Observable<KeyValueTable | null>;
        getEntries?: () => Observable<ApiGetRequest<KeyValueTableEntryListItem>>;
        initialState?: Record<string, unknown>;
        /** Whether the flow is read-only (no Flows Update); editable by default. */
        readOnly?: boolean;
    } = {}
): {
    panel: KeyValueNodePanelComponent;
    fixture: ComponentFixture<KeyValueNodePanelComponent>;
    triggerAutosave: ReturnType<typeof vi.fn>;
    toastError: ReturnType<typeof vi.fn>;
    openDialog: ReturnType<typeof vi.fn>;
    reloadTables: ReturnType<typeof vi.fn>;
    storedTables: WritableSignal<KeyValueTable[]>;
    /** What the user may do on Key-Value Tables; set it to change permissions after opening. */
    permittedActions: WritableSignal<ActionCode[]>;
    /** Whether the flow is read-only; set it to change that after opening. */
    flowReadOnly: WritableSignal<boolean>;
} {
    const triggerAutosave = vi.fn();
    const toastError = vi.fn();
    const openDialog = vi.fn(() => ({ closed: createdTable }));
    const storedTables = signal<KeyValueTable[]>(tables);
    const permittedActions = signal<ActionCode[]>(actions);
    const flowReadOnly = signal(readOnly);
    const reloadTables = vi.fn(() => of(storedTables()));
    TestBed.configureTestingModule({
        providers: [
            { provide: KeyValueTablesApiService, useValue: { lookupEntries: () => of({}), getEntries } },
            {
                provide: KeyValueTablesStorageService,
                useValue: { tables: storedTables, loadTables: () => of(storedTables()), reloadTables },
            },
            {
                provide: PermissionsService,
                useValue: { can: (_resource: string, action: ActionCode) => permittedActions().includes(action) },
            },
            // A Key-Value node is not a trigger node, so it is read-only exactly when the flow is.
            {
                provide: FlowReadOnlyService,
                useValue: {
                    isReadOnly: flowReadOnly,
                    isNodeTypeReadOnly: () => flowReadOnly(),
                    isNodeReadOnly: () => flowReadOnly(),
                    isNodeFileAccessLocked: () => false,
                    notifyBlocked: vi.fn(),
                    notifyNodeTypeBlocked: vi.fn(),
                },
            },
            { provide: Dialog, useValue: { open: openDialog } },
            NodeAuthorshipStore,
            {
                provide: SidePanelService,
                useValue: {
                    triggerAutosave,
                    autosaveTrigger: signal(0),
                    expandRequest: signal(false),
                    clearExpandRequest: vi.fn(),
                    clearSelection: vi.fn(),
                },
            },
            { provide: ToastService, useValue: { error: toastError, success: vi.fn() } },
            { provide: FlowService, useValue: { startNodeInitialState: signal(initialState) } },
            // FlowGraphComponent provides it in the app, so it outlives any one panel.
            KeyValueEntryDraftsService,
        ],
    });
    TestBed.overrideComponent(KeyValueNodePanelComponent, {
        set: renderTemplate
            ? {
                  imports: [
                      ReactiveFormsModule,
                      NgTemplateOutlet,
                      FormControlStubComponent,
                      MatTooltip,
                      SelectDropdownComponent,
                      SelectDropdownTriggerDirective,
                      DiffFieldMarkComponent,
                  ],
                  schemas: [CUSTOM_ELEMENTS_SCHEMA],
              }
            : { template: '', imports: [] },
    });
    const fixture = openPanel(node);
    return {
        panel: fixture.componentInstance,
        fixture,
        triggerAutosave,
        toastError,
        openDialog,
        reloadTables,
        storedTables,
        permittedActions,
        flowReadOnly,
    };
}

function flowOf(node: KeyValueNodeModel): FlowModel {
    return { nodes: [node], connections: [] } as unknown as FlowModel;
}

describe('KeyValueNodePanelComponent', () => {
    // jsdom has no ResizeObserver; the table name's tooltip, shown only for a cut-short name, needs one.
    beforeEach(() =>
        vi.stubGlobal(
            'ResizeObserver',
            class {
                observe(): void {}
                unobserve(): void {}
                disconnect(): void {}
            }
        )
    );
    afterEach(() => vi.useRealTimers());

    it('saves no update for an unchanged node, and saves edited values trimmed without a stale input map or output path', () => {
        const loaded = mapKeyValueNodeToModel(DTO);
        const { panel: unchanged } = createPanel(loaded);
        expect(getNodeDiff(flowOf(loaded), flowOf(unchanged.onSave()!)).keyValueNodes.toUpdate).toEqual([]);
        TestBed.resetTestingModule();

        const { panel } = createPanel({
            ...mapKeyValueNodeToModel({ ...DTO, mode: 'write', input_map: { user_id: 'variables.user.id' } }),
            output_variable_path: 'variables.saved',
        });
        entriesOf(panel).at(0).patchValue({ value: '  variables.user.name ' });

        const saved = panel.onSave()!;
        expect(saved.data.entries).toEqual([
            { key: 'profile', value: 'variables.user.name' },
            { key: 'plan', value: 'variables.plan' },
        ]);
        expect(saved.input_map).toEqual({});
        expect(saved.output_variable_path).toBeNull();
    });

    it('gives each row its own value back after a trip through delete, also after reopening, but not into another node', () => {
        const entries: KeyValueEntry[] = [
            { key: 'profile', value: 'variables.first' },
            { key: 'plan', value: 'variables.plan' },
            { key: 'profile', value: 'variables.second' },
        ];
        const { panel, fixture } = createPanel(nodeWith('read', entries));
        const mode = panel.form.get('mode')!;

        mode.setValue('delete');
        expect(panel.onSave()!.data.entries).toEqual([{ key: 'profile' }, { key: 'plan' }, { key: 'profile' }]);
        // A row keeps its value when its key is renamed in delete mode.
        entriesOf(panel).at(1).patchValue({ key: 'tier' });
        mode.setValue('read');
        expect(panel.onSave()!.data.entries).toEqual([
            { key: 'profile', value: 'variables.first' },
            { key: 'tier', value: 'variables.plan' },
            { key: 'profile', value: 'variables.second' },
        ]);

        mode.setValue('delete');
        const closed = panel.onSave()!;
        expect(closed.data).toEqual({
            key_value_table: 3,
            mode: 'delete',
            entries: [{ key: 'profile' }, { key: 'tier' }, { key: 'profile' }],
        });
        fixture.destroy();
        const reopened = openPanel(closed).componentInstance;
        reopened.form.get('mode')!.setValue('write');
        expect(entriesOf(reopened).getRawValue()).toEqual([
            { key: 'profile', value: 'variables.first' },
            { key: 'tier', value: 'variables.plan' },
            { key: 'profile', value: 'variables.second' },
        ]);

        const other = openPanel({ ...nodeWith('delete', [{ key: 'profile' }]), id: 'other-node' }).componentInstance;
        other.form.get('mode')!.setValue('write');
        expect(entriesOf(other).getRawValue()).toEqual([{ key: 'profile', value: 'variables.' }]);
    });

    // Regression: the canvas kept the old mode forever, because the switch leaves entries invalid
    // and autosave and panel close both dropped an invalid node.
    it('puts a new mode on the canvas even when it leaves entries invalid, while the flow save refuses them and says why', () => {
        vi.useFakeTimers();
        const { panel, triggerAutosave, toastError } = createPanel(
            nodeWith('delete', [{ key: 'profile_{variables.user.id}' }])
        );

        panel.form.get('mode')!.setValue('write');
        vi.advanceTimersByTime(300);
        expect(triggerAutosave).toHaveBeenCalledTimes(1);

        // What the panel shell writes to the flow on autosave and on close.
        expect(panel.onSave()!.data).toEqual({
            key_value_table: 3,
            mode: 'write',
            entries: [{ key: 'profile_{variables.user.id}', value: 'variables.' }],
        });
        // Ctrl+S and the flow save refuse the invalid entries.
        expect(panel.onSaveSilently()).toBeNull();
        expect(panel.captureForValidation()).toBeNull();
        expect(toastError).toHaveBeenCalledWith(expect.stringContaining('Key-Value #1'));
    });

    it('leaves blank rows out of the save without blocking it, but blocks a row with only a value typed', () => {
        const { panel, fixture } = createPanel(nodeWith('write', [{ key: 'plan', value: 'variables.plan' }]), {
            renderTemplate: true,
        });
        fixture.nativeElement.querySelector('.add-entry').click();
        fixture.detectChanges();
        const added = entriesOf(panel).at(1);

        expect(panel.captureForValidation()!.data.entries).toEqual([{ key: 'plan', value: 'variables.plan' }]);

        added.patchValue({ value: 'variables.user' });
        expect(panel.captureForValidation()).toBeNull();
    });

    describe('panel and flow save agree', () => {
        // Entries as they sit in the flow: no empty rows.
        const cases: [KeyValueMode, KeyValueEntry[]][] = [
            ['delete', [{ key: 'profile_{variables.user.id}' }]],
            ['delete', [{ key: 'p_{user_id}' }]],
            ['delete', [{ key: 'k'.repeat(513) }]],
            ['delete', [{ key: 'p_{variables._id}' }]],
            ['write', [{ key: 'a', value: 'variables.a|0' }]],
            ['write', [{ key: 'a', value: 'variables.' }]],
            ['write', [{ key: 'a', value: 'variables.a-b|0' }]],
            ['write', [{ key: 'a', value: '   ' }]],
            [
                'write',
                [
                    { key: 'a', value: 'variables.same' },
                    { key: 'b', value: 'variables.same' },
                ],
            ],
            [
                'write',
                [
                    { key: 'a', value: 'variables.same' },
                    { key: 'b', value: 'variables.same|0' },
                ],
            ],
            [
                'write',
                [
                    { key: 'key2', value: 'variables.a' },
                    { key: 'key2', value: 'variables.a' },
                ],
            ],
            [
                'write',
                [
                    { key: 'key2', value: 'variables.a' },
                    { key: 'key3', value: 'variables.a' },
                ],
            ],
            [
                'write',
                [
                    { key: 'a', value: 'variables.x' },
                    { key: ' a ', value: 'variables.y' },
                ],
            ],
            [
                'write',
                [
                    { key: 'a', value: 'variables.x' },
                    { key: 'A', value: 'variables.y|variables.x' },
                ],
            ],
            ['delete', [{ key: 'a' }, { key: 'a' }]],
            [
                'read',
                [
                    { key: 'a', value: 'variables.x' },
                    { key: 'a', value: 'variables.y' },
                ],
            ],
            [
                'read',
                [
                    { key: 'a', value: 'variables.x' },
                    { key: 'a', value: 'variables.x' },
                ],
            ],
            [
                'read',
                [
                    { key: 'key1', value: 'variables.my_var' },
                    { key: 'key2', value: 'variables.my_var' },
                ],
            ],
            [
                'read',
                [
                    { key: 'a', value: 'variables.x|0' },
                    { key: 'b', value: 'variables.x|0' },
                ],
            ],
            [
                'read',
                [
                    { key: 'a', value: 'variables.user' },
                    { key: 'b', value: 'variables.user.name' },
                ],
            ],
            [
                'read',
                [
                    { key: 'a', value: 'variables.user.name' },
                    { key: 'b', value: 'variables.user' },
                ],
            ],
            [
                'read',
                [
                    { key: 'a', value: 'variables.user[0]' },
                    { key: 'b', value: 'variables.user' },
                ],
            ],
            [
                'read',
                [
                    { key: 'a', value: 'variables.user' },
                    { key: 'b', value: 'variables.username' },
                ],
            ],
            ['read', [{ key: 'a', value: 'variables.items' }]],
            ['read', [{ key: 'a', value: 'variables.a[01]' }]],
            ['write', [{ key: 'p_{variables.a[10]}', value: 'variables.a[0]|0' }]],
            ['delete', Array.from({ length: 500 }, (_, index) => ({ key: `k${index}` }))],
            ['delete', Array.from({ length: 501 }, (_, index) => ({ key: `k${index}` }))],
            ['write', [{ key: 'a', value: 'variables.cart.keys|0' }]],
            ['delete', [{ key: 'p_{variables.cart.get}' }]],
            ['read', [{ key: 'a', value: 'variables.a' }]],
            ['read', [{ key: 'a', value: 'variables.a|0' }]],
            ['read', [{ key: 'a', value: 'variables._a' }]],
            [
                'read',
                [
                    { key: 'a', value: 'variables.x' },
                    { key: 'b', value: ' variables.x ' },
                ],
            ],
            [
                'read',
                [
                    { key: 'a', value: 'user.name' },
                    { key: 'b', value: 'user.name' },
                ],
            ],
        ];

        it('gives the same verdict for every case', () => {
            for (const [mode, entries] of cases) {
                const { panel } = createPanel(nodeWith(mode, entries));
                const panelVerdict = panel.captureForValidation() !== null;
                const flowVerdict = hasValidKeyValueEntries({ key_value_table: 3, mode, entries });

                expect({ mode, entries, verdict: panelVerdict }).toEqual({ mode, entries, verdict: flowVerdict });
                TestBed.resetTestingModule();
            }
        });
    });

    it.each<[string, KeyValueNodeModel, ActionCode[]]>([
        [
            'a write node without Create',
            nodeWith('write', [{ key: 'profile', value: 'variables.user' }]),
            [ActionCode.Read, ActionCode.Update],
        ],
        [
            'a delete node without Delete',
            nodeWith('delete', [{ key: 'profile' }]),
            [ActionCode.Read, ActionCode.Create, ActionCode.Update],
        ],
    ])('locks the mode, table and keys of %s, saving them as they were', (_label, node, actions) => {
        const { panel } = createPanel(node, { renderTemplate: true, actions });

        expect(['mode', 'key_value_table', 'entries'].map((name) => panel.form.get(name)!.disabled)).toEqual([
            true,
            true,
            true,
        ]);
        panel.form.get('node_name')!.setValue('Renamed');
        const saved = panel.onSave()!;
        expect(saved.node_name).toBe('Renamed');
        expect(saved.data).toEqual(node.data);
    });

    it('puts back the node the flow holds when the flow turns read-only mid-edit, and saves nothing', () => {
        vi.useFakeTimers();
        const { panel, fixture, flowReadOnly, triggerAutosave, toastError } = createPanel(
            nodeWith('write', [{ key: 'profile', value: 'variables.user' }]),
            { renderTemplate: true }
        );
        panel.form.get('node_name')!.setValue('Renamed');
        panel.form.get('mode')!.setValue('delete');
        fixture.detectChanges();
        vi.advanceTimersByTime(1000);
        triggerAutosave.mockClear();

        flowReadOnly.set(true);
        fixture.detectChanges();
        vi.advanceTimersByTime(1000);

        expect(panel.form.disabled).toBe(true);
        expect(panel.form.getRawValue()).toMatchObject({ node_name: 'Key-Value', mode: 'write' });
        expect(triggerAutosave).not.toHaveBeenCalled();
        expect(panel.onSave()).toBeNull();
        expect(panel.onSaveSilently()).toBeNull();
        expect(panel.captureForValidation()).toBeNull();
        expect(toastError).not.toHaveBeenCalled();

        flowReadOnly.set(false);
        fixture.detectChanges();
        expect(panel.form.enabled).toBe(true);
    });

    it('opens a node in a read-only flow with nothing that edits it, and saves nothing', () => {
        const { panel, fixture, openDialog } = createPanel(
            nodeWith('write', [{ key: 'profile', value: 'variables.user' }]),
            { renderTemplate: true, readOnly: true }
        );

        expect(panel.form.disabled).toBe(true);
        expect(fixture.nativeElement.querySelector('.add-entry')).toBeNull();
        expect(fixture.nativeElement.querySelector('.remove-entry')).toBeNull();
        // Nor does the table list open, so its "+" can't create a table.
        fixture.nativeElement.querySelector('.dropdown-trigger').click();
        fixture.detectChanges();
        expect(document.querySelector('.select-dropdown__action')).toBeNull();
        expect(openDialog).not.toHaveBeenCalled();

        expect(panel.onSave()).toBeNull();
        expect(panel.onSaveSilently()).toBeNull();
        expect(panel.captureForValidation()).toBeNull();
    });

    describe('mode switching', () => {
        it('gives a row its own value back after the row above it with the same key is removed in delete mode', () => {
            const { panel, fixture } = createPanel(
                nodeWith('write', [
                    { key: 'profile', value: 'variables.first' },
                    { key: 'profile', value: 'variables.second' },
                ])
            );

            panel.form.get('mode')!.setValue('delete');
            entriesOf(panel).removeAt(0);
            panel.form.get('mode')!.setValue('write');
            expect(entriesOf(panel).getRawValue()).toEqual([{ key: 'profile', value: 'variables.second' }]);

            // Also once the panel is closed in delete mode and opened again.
            panel.form.get('mode')!.setValue('delete');
            const closed = panel.onSave()!;
            fixture.destroy();
            const reopened = openPanel(closed).componentInstance;
            reopened.form.get('mode')!.setValue('write');

            expect(entriesOf(reopened).getRawValue()).toEqual([{ key: 'profile', value: 'variables.second' }]);
        });

        it('gives rows with no key yet their own values back after a key is typed in delete mode', () => {
            const { panel, fixture } = createPanel(nodeWith('write', []), { renderTemplate: true });
            // The node opens on one blank row; Add key adds the second.
            for (const [row, value] of ['variables.v1', 'variables.v2'].entries()) {
                if (row > 0) fixture.nativeElement.querySelector('.add-entry').click();
                entriesOf(panel)
                    .at(entriesOf(panel).length - 1)
                    .patchValue({ value });
            }

            panel.form.get('mode')!.setValue('delete');
            entriesOf(panel).at(0).patchValue({ key: 'a' });
            panel.form.get('mode')!.setValue('write');

            expect(entriesOf(panel).getRawValue()).toEqual([
                { key: 'a', value: 'variables.v1' },
                { key: '', value: 'variables.v2' },
            ]);
        });

        it('still holds back an invalid node name', () => {
            const { panel } = createPanel(mapKeyValueNodeToModel(DTO));

            panel.form.get('node_name')!.setValue('');

            expect(panel.onSave()).toBeNull();
            expect(panel.onSaveSilently()).toBeNull();
        });
    });

    describe('entry validation', () => {
        it('accepts only state paths as read and write values, with a default only for write', () => {
            const invalidPaths = [
                'name',
                'variables',
                'variables.',
                'variables[0]',
                '   ',
                'variables.user-name',
                'variables.a b',
                'variables._private',
                'variables.user.__class__',
                'variables.user-name|0',
            ];
            const validPaths: Record<'read' | 'write', string[]> = {
                read: ['variables.a.b', 'variables.tags[0].name', ' variables.a ', 'variables.a_b'],
                write: ['variables.a.b', 'variables.x|0', 'variables.x|', 'variables.tags[0]', ' variables.a '],
            };
            for (const mode of ['read', 'write'] as const) {
                const { panel } = createPanel(nodeWith(mode, [{ key: 'profile', value: '' }]));
                const value = entriesOf(panel).at(0).get('value')!;

                for (const path of validPaths[mode]) {
                    value.setValue(path);
                    expect({ path, valid: value.valid }).toEqual({ path, valid: true });
                }
                for (const path of mode === 'read' ? [...invalidPaths, 'variables.x|0'] : invalidPaths) {
                    value.setValue(path);
                    expect({ path, valid: value.valid }).toEqual({ path, valid: false });
                }
                TestBed.resetTestingModule();
            }
        });

        it('blocks the flow save while two write rows share a key, and lets it through once one changes', () => {
            const { panel } = createPanel(
                nodeWith('write', [
                    { key: 'profile', value: 'variables.user' },
                    { key: 'plan', value: 'variables.plan' },
                ])
            );

            entriesOf(panel).at(1).patchValue({ key: 'profile' });
            expect(panel.captureForValidation()).toBeNull();

            // Fixing one row clears the other, which did not change.
            entriesOf(panel).at(1).patchValue({ key: 'plan' });
            expect(panel.captureForValidation()).not.toBeNull();
        });

        it.each([
            ['variables.my_var', ' variables.my_var '],
            ['variables.user', 'variables.user.name'],
            ['variables.user.name', 'variables.user'],
            ['variables.user', 'variables.user[0]'],
            ['variables.user[0]', 'variables.user'],
        ])(
            'blocks the flow save while read rows fill %s and %s, and lets it through once one changes',
            (first, second) => {
                const { panel } = createPanel(
                    nodeWith('read', [
                        { key: 'a', value: first },
                        { key: 'b', value: 'variables.plan' },
                    ])
                );

                entriesOf(panel).at(1).patchValue({ value: second });
                expect(panel.captureForValidation()).toBeNull();

                // Fixing one row clears the other, which did not change.
                entriesOf(panel).at(1).patchValue({ value: 'variables.plan' });
                expect(panel.captureForValidation()).not.toBeNull();
            }
        );

        it('lets the flow save through once one of two rows filling a variable is removed', () => {
            const { panel, fixture } = createPanel(
                nodeWith('read', [
                    { key: 'a', value: 'variables.my_var' },
                    { key: 'b', value: 'variables.my_var' },
                    { key: 'c', value: 'variables.other' },
                ]),
                { renderTemplate: true }
            );
            expect(panel.form.valid).toBe(false);

            fixture.nativeElement.querySelectorAll('.remove-entry')[1].click();
            fixture.detectChanges();

            expect(panel.form.valid).toBe(true);
            expect(panel.captureForValidation()!.data.entries).toEqual([
                { key: 'a', value: 'variables.my_var' },
                { key: 'c', value: 'variables.other' },
            ]);
        });

        it('checks the rule of the new mode on a switch between read and write', () => {
            const { panel } = createPanel(
                nodeWith('write', [
                    { key: 'a', value: 'variables.same' },
                    { key: 'b', value: 'variables.same' },
                ])
            );
            expect(panel.form.valid).toBe(true);

            // Write rows may share a variable, read rows may not.
            panel.form.get('mode')!.setValue('read');
            expect(panel.form.valid).toBe(false);

            // Read rows may share a key, write rows may not.
            entriesOf(panel).at(1).patchValue({ key: 'a', value: 'variables.other' });
            expect(panel.form.valid).toBe(true);
            panel.form.get('mode')!.setValue('write');
            expect(panel.form.valid).toBe(false);

            // Through delete and back to read: the restored values repeat nothing.
            panel.form.get('mode')!.setValue('delete');
            panel.form.get('mode')!.setValue('read');
            expect(panel.form.valid).toBe(true);
        });
    });

    describe('key suggestions', () => {
        const page = (keys: string[]): ApiGetRequest<KeyValueTableEntryListItem> => ({
            count: keys.length,
            next: null,
            previous: null,
            results: keys.map((key) => ({ key }) as KeyValueTableEntryListItem),
        });
        const typeKey = (fixture: ComponentFixture<KeyValueNodePanelComponent>, text: string): HTMLInputElement => {
            const input: HTMLInputElement = fixture.nativeElement.querySelector('input[aria-label="Key"]');
            input.value = text;
            input.dispatchEvent(new Event('input'));
            vi.advanceTimersByTime(250);
            fixture.detectChanges();
            return input;
        };
        const suggestionItems = (): HTMLElement[] => Array.from(document.querySelectorAll<HTMLElement>('.vdo-item'));
        const firstKey = (panel: KeyValueNodePanelComponent): string => entriesOf(panel).at(0).get('key')!.value;

        beforeEach(() => vi.useFakeTimers());

        it('searches the selected table and fills the key with the clicked suggestion', () => {
            const getEntries = vi.fn(() => of(page(['greeting', 'greeting_formal'])));
            const { panel, fixture } = createPanel(mapKeyValueNodeToModel(DTO), {
                renderTemplate: true,
                getEntries,
            });

            typeKey(fixture, 'gre');

            expect(getEntries).toHaveBeenCalledWith({ table: 3, search: 'gre', limit: 20, offset: 0 });
            suggestionItems()[1].click();
            fixture.detectChanges();

            expect(panel.onSave()!.data.entries).toEqual([
                { key: 'greeting_formal', value: 'variables.user' },
                { key: 'plan', value: 'variables.plan' },
            ]);
        });

        it('does not search a key built from placeholders', () => {
            const getEntries = vi.fn(() => of(page(['profile_1'])));
            const { fixture } = createPanel(mapKeyValueNodeToModel(DTO), {
                renderTemplate: true,
                getEntries,
            });

            typeKey(fixture, 'profile_{');

            expect(getEntries).not.toHaveBeenCalled();
            expect(suggestionItems()).toEqual([]);
        });

        it('lets an open list write into no row once the flow turns read-only', () => {
            const { panel, fixture, flowReadOnly } = createPanel(mapKeyValueNodeToModel(DTO), {
                renderTemplate: true,
                getEntries: () => of(page(['greeting', 'greeting_formal'])),
            });
            const input = typeKey(fixture, 'gre');
            expect(suggestionItems().length).toBe(2);

            flowReadOnly.set(true);
            fixture.detectChanges();
            input.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter' }));
            fixture.detectChanges();

            // The relock put back the key the flow holds; the list picked nothing into it.
            expect(firstKey(panel)).toBe('profile');
        });

        it('drops a key search still pending when the flow turns read-only', () => {
            const getEntries = vi.fn(() => of(page(['greeting'])));
            const { fixture, flowReadOnly } = createPanel(mapKeyValueNodeToModel(DTO), {
                renderTemplate: true,
                getEntries,
            });
            const input: HTMLInputElement = fixture.nativeElement.querySelector('input[aria-label="Key"]');
            input.value = 'gre';
            input.dispatchEvent(new Event('input'));

            flowReadOnly.set(true);
            fixture.detectChanges();
            vi.advanceTimersByTime(250);
            fixture.detectChanges();

            expect(getEntries).not.toHaveBeenCalled();
            expect(suggestionItems()).toEqual([]);
        });
    });

    describe('variable snippets in a key placeholder', () => {
        // jsdom has no scrollIntoView, which the picker calls on the highlighted row.
        beforeEach(() => (Element.prototype.scrollIntoView = vi.fn()));
        afterEach(() => delete (Element.prototype as Partial<Element>).scrollIntoView);
        /** Types a key with the caret at `caret`, or at its end. */
        const typeKey = (
            fixture: ComponentFixture<KeyValueNodePanelComponent>,
            text: string,
            caret = text.length
        ): void => {
            const input: HTMLInputElement = fixture.nativeElement.querySelector('input[aria-label="Key"]');
            input.value = text;
            input.setSelectionRange(caret, caret);
            input.dispatchEvent(new Event('input'));
            fixture.detectChanges();
        };
        const pickFirstSnippet = (fixture: ComponentFixture<KeyValueNodePanelComponent>): void => {
            document.querySelectorAll<HTMLElement>('.vpf-item')[0].click();
            fixture.detectChanges();
        };
        const keyOf = (panel: KeyValueNodePanelComponent): string => entriesOf(panel).at(0).get('key')!.value;
        const openPanelWithState = (): ReturnType<typeof createPanel> =>
            createPanel(nodeWith('write', [{ key: '', value: 'variables.plan' }]), {
                renderTemplate: true,
                getEntries: () => of({ count: 0, next: null, previous: null, results: [] }),
                initialState: { variables: { user: { id: 1 }, plan: 'free' } },
            });

        it('inserts the clicked path and closes the placeholder', () => {
            const { panel, fixture } = openPanelWithState();

            typeKey(fixture, 'profile_{variables.user.');
            pickFirstSnippet(fixture);

            expect(keyOf(panel)).toBe('profile_{variables.user.id}');
            expect(entriesOf(panel).at(0).get('key')!.dirty).toBe(true);
        });

        it('keeps a closing } that is already there, and the text after it', () => {
            const { panel, fixture } = openPanelWithState();

            typeKey(fixture, 'p_{variables.user.}_x', 'p_{variables.user.'.length);
            pickFirstSnippet(fixture);

            expect(keyOf(panel)).toBe('p_{variables.user.id}_x');
        });
    });

    describe('mode permissions', () => {
        const { Create, Read, Update, Delete } = ActionCode;
        // What the Mode select is offered.
        const modeNames = (fixture: ComponentFixture<KeyValueNodePanelComponent>): string[] =>
            (fixture.debugElement.query(By.css('app-select')).componentInstance as FormControlStubComponent)
                .items()
                .map((item) => item.name);
        const lockable = (panel: KeyValueNodePanelComponent): boolean[] =>
            ['mode', 'key_value_table', 'entries'].map((name) => panel.form.get(name)!.disabled);
        const readNode = nodeWith('read', [{ key: 'profile', value: 'variables.user' }]);
        const writeNode = nodeWith('write', [{ key: 'profile', value: 'variables.user' }]);

        it.each<[string, ActionCode[], string[]]>([
            ['View', [Read], ['Read']],
            ['View, Create and Edit', [Read, Create, Update], ['Read', 'Write']],
            // Write needs both Create and Edit.
            ['View and Create', [Read, Create], ['Read']],
            // Delete needs View as well as Delete.
            ['View and Delete', [Read, Delete], ['Read', 'Delete']],
            // As for a superadmin too: PermissionsService.can() allows a superadmin every action.
            ['every action', [Create, Read, Update, Delete], ['Read', 'Write', 'Delete']],
        ])('offers only the modes the user may configure, with %s', (_label, actions, names) => {
            const { panel, fixture } = createPanel(readNode, { renderTemplate: true, actions });

            expect(modeNames(fixture)).toEqual(names);
            expect(lockable(panel)).toEqual([false, false, false]);
        });

        it.each<[string, KeyValueNodeModel, ActionCode[], string[]]>([
            ['a read node with just Delete', readNode, [Delete], ['Read']],
            ['a delete node with just Delete', nodeWith('delete', [{ key: 'profile' }]), [Delete], ['Delete']],
            ['a write node with Create, Edit and Delete', writeNode, [Create, Update, Delete], ['Write']],
        ])('locks %s, offering only its saved mode, as View is missing', (_label, node, actions, names) => {
            const { panel, fixture } = createPanel(node, { renderTemplate: true, actions });

            expect(modeNames(fixture)).toEqual(names);
            expect(lockable(panel)).toEqual([true, true, true]);
            expect(panel.form.get('node_name')!.enabled).toBe(true);
        });

        it('follows permissions that arrive or change after the panel opens, e.g. on an org switch', () => {
            vi.useFakeTimers();
            const { panel, fixture, permittedActions, triggerAutosave } = createPanel(writeNode, {
                renderTemplate: true,
                actions: [],
            });
            expect(lockable(panel)).toEqual([true, true, true]);

            permittedActions.set([Create, Read, Update, Delete]);
            fixture.detectChanges();
            vi.advanceTimersByTime(1000);

            expect(lockable(panel)).toEqual([false, false, false]);
            expect(triggerAutosave).not.toHaveBeenCalled();
            expect(panel.isDirty()).toBe(false);

            permittedActions.set([Read]);
            fixture.detectChanges();

            expect(lockable(panel)).toEqual([true, true, true]);
        });

        it('puts the saved mode, table and keys back when a relock comes mid-edit', () => {
            vi.useFakeTimers();
            const { panel, fixture, permittedActions, triggerAutosave } = createPanel(writeNode, {
                renderTemplate: true,
            });
            panel.form.get('mode')!.setValue('delete');
            panel.form.get('key_value_table')!.setValue(4);
            entriesOf(panel).at(0).patchValue({ key: 'edited' });
            fixture.detectChanges();
            vi.advanceTimersByTime(1000);
            triggerAutosave.mockClear();

            permittedActions.set([Read]);
            fixture.detectChanges();
            vi.advanceTimersByTime(1000);

            expect(lockable(panel)).toEqual([true, true, true]);
            expect(panel.onSave()!.data).toEqual({
                mode: 'write',
                key_value_table: 3,
                entries: [{ key: 'profile', value: 'variables.user' }],
            });
            expect(triggerAutosave).not.toHaveBeenCalled();
        });

        it('lets a locked node with an old invalid key past the panel check, which the flow save still refuses', () => {
            const node = nodeWith('write', [{ key: 'user-1', value: 'variables.user' }]);
            const { panel } = createPanel(node, { actions: [Read] });

            const captured = panel.captureForValidation();

            expect(captured).not.toBeNull();
            expect(hasValidKeyValueEntries(captured!.data)).toBe(false);
        });
    });

    describe('table picker', () => {
        const table = (id: number, name: string): KeyValueTable =>
            ({ id, name, description: '', entry_count: 0 }) as KeyValueTable;
        const TABLES = [table(3, 'profiles'), table(4, 'orders')];

        const openDropdown = (fixture: ComponentFixture<KeyValueNodePanelComponent>): void => {
            fixture.nativeElement.querySelector('.dropdown-trigger').click();
            fixture.detectChanges();
        };
        const clickRow = (fixture: ComponentFixture<KeyValueNodePanelComponent>, name: string): void => {
            Array.from(document.querySelectorAll<HTMLElement>('.select-dropdown__row'))
                .find((row) => row.textContent!.trim() === name)!
                .click();
            fixture.detectChanges();
        };
        const createButton = (): HTMLButtonElement | null =>
            document.querySelector<HTMLButtonElement>('.select-dropdown__action');

        it.each<[string, number | null]>([
            ['orders', 4],
            ['No table', null],
        ])('saves the table picked as "%s"', (name, saved) => {
            const { panel, fixture } = createPanel(mapKeyValueNodeToModel(DTO), {
                renderTemplate: true,
                tables: TABLES,
            });

            openDropdown(fixture);
            clickRow(fixture, name);

            expect(panel.onSave()!.data.key_value_table).toBe(saved);
        });

        it.each<[string, ActionCode[], boolean]>([
            ['without', [ActionCode.Read, ActionCode.Update, ActionCode.Delete], false],
            ['with', [ActionCode.Create, ActionCode.Read, ActionCode.Update, ActionCode.Delete], true],
        ])('offers creating a table only %s the right to create one', (_label, actions, offered) => {
            const { fixture } = createPanel(mapKeyValueNodeToModel(DTO), {
                renderTemplate: true,
                tables: TABLES,
                actions,
            });

            openDropdown(fixture);

            expect(createButton() !== null).toBe(offered);
        });

        it('selects and saves a created table', () => {
            const created = new Subject<KeyValueTable | null>();
            const { panel, fixture, reloadTables, storedTables } = createPanel(mapKeyValueNodeToModel(DTO), {
                renderTemplate: true,
                tables: TABLES,
                createdTable: created,
            });
            reloadTables.mockImplementation(() => {
                storedTables.set([...TABLES, table(7, 'sessions')]);
                return of(storedTables());
            });

            openDropdown(fixture);
            createButton()!.click();
            created.next(table(7, 'sessions'));
            fixture.detectChanges();

            expect(panel.form.get('key_value_table')!.dirty).toBe(true);
            expect(panel.onSave()!.data.key_value_table).toBe(7);
        });

        it('keeps the selection when the create dialog is cancelled', () => {
            const created = new Subject<KeyValueTable | null>();
            const { panel, fixture } = createPanel(mapKeyValueNodeToModel(DTO), {
                renderTemplate: true,
                tables: TABLES,
                createdTable: created,
            });

            openDropdown(fixture);
            createButton()!.click();
            created.next(null);
            fixture.detectChanges();

            expect(panel.form.get('key_value_table')!.dirty).toBe(false);
            expect(panel.onSave()!.data.key_value_table).toBe(3);
        });
    });
});
