import { TestBed } from '@angular/core/testing';
import { ActionCode, ResourceCode } from '@shared/models';

import { GetGraphLightRequest } from '../../../features/flows/models/graph.model';
import { KeymapService } from '../../services/keymap.service';
import { grantPermissions } from '../../utils/testing/permissions.fixture';
import { ShortcutsEditorComponent } from './shortcuts-editor.component';
import { createShortcutsFixture, EVERY_FLOW_PERMISSION } from './testing/shortcuts-editor.fixture';

const THIS_FLOW: GetGraphLightRequest = { id: 1, uuid: 'uuid-1', name: 'Onboarding', description: '' };
const FLOWS: GetGraphLightRequest[] = [
    THIS_FLOW,
    { id: 12, uuid: 'uuid-12', name: 'Billing', description: '' },
    { id: 34, uuid: 'uuid-34', name: 'Support', description: '' },
];

/** The Flow actions rows, in order, for a user who may use every flow toolbar button. */
const FLOW_LABELS = [
    'Run',
    'Stop session',
    'Sessions',
    'Open / close chat',
    'Get cURL',
    'Auto arrange',
    'Add files',
    'Export / Import menu',
    'Extract to Subflow',
    'Flow settings',
    'Domain',
];

describe('ShortcutsEditorComponent', () => {
    const {
        toasts,
        setUp,
        tearDown,
        create,
        loadUser,
        loadSettings,
        render,
        nextPatch,
        text,
        rowElementsOf,
        readRow,
        nodeRow,
        customRows,
        buttonNamed,
        hasButton,
        click,
        editor,
        actionPicker,
        keysBox,
        saveButton,
        feedback,
        pickAction,
        press,
        record,
        startAdding,
    } = createShortcutsFixture(ShortcutsEditorComponent);

    afterEach(() => tearDown());

    function openEditor(flows?: GetGraphLightRequest[]): void {
        create(flows ? { flows, currentFlowId: THIS_FLOW.id } : {});
        render();
    }

    function flowRow(label: string): string {
        const row = rowElementsOf('Flow actions').find((candidate) => readRow(candidate).label === label)!;
        return text(row.querySelector('.shortcuts__keys')!);
    }

    function flowRowLabels(): string[] {
        return rowElementsOf('Flow actions').map((row) => readRow(row).label);
    }

    function confirmationDialog(): Element {
        return [...document.querySelectorAll('app-confirmation-dialog')].at(-1)!;
    }

    function flowPicker(): HTMLInputElement | null {
        const pickers = editor()!.querySelectorAll<HTMLInputElement>('input[role="combobox"]');
        return pickers.length > 1 ? pickers[1] : null;
    }

    function optionsFor(input: HTMLInputElement, query: string): string[] {
        input.focus();
        input.value = query;
        input.dispatchEvent(new Event('input'));
        render();
        const listId = input.getAttribute('aria-controls');
        const list = listId ? document.getElementById(listId) : null;
        const found = list
            ? list.querySelectorAll('[role="option"]')
            : document.querySelectorAll('.shortcut-picker__overlay-panel [role="option"]');
        return Array.from(found, text);
    }

    function pickFlow(name: string): void {
        const input = flowPicker()!;
        input.focus();
        input.value = name.slice(0, 3);
        input.dispatchEvent(new Event('input'));
        render();
        const listId = input.getAttribute('aria-controls');
        const list = listId ? document.getElementById(listId) : null;
        const options = list
            ? list.querySelectorAll('[role="option"]')
            : document.querySelectorAll('.shortcut-picker__overlay-panel [role="option"]');
        const option = Array.from(options).find((candidate) => text(candidate) === name);
        if (!option) throw new Error(`No "${name}" flow in the picker`);
        (option as HTMLElement).click();
        render();
    }

    it("adds a shortcut on a node's key, saves it and leaves that node without a key", () => {
        setUp();
        const pythonNode = vi.fn();
        TestBed.inject(KeymapService).register('node.python', pythonNode);
        openEditor();

        startAdding();
        pickAction('Agent Node');
        record({ key: 'P', code: 'KeyP', shiftKey: true });
        expect(pythonNode).not.toHaveBeenCalled();
        click(saveButton());

        expect(customRows()).toEqual([{ label: 'Agent Node', keys: 'Shift P' }]);
        expect(nodeRow('Python Node')).toBe('Not set');
        const patch = nextPatch();
        expect(patch.body).toEqual({
            custom_shortcuts: { overrides: {}, custom: [{ action: 'node.agent', keys: 'Shift+KeyP' }] },
        });
        patch.succeed();
    });

    it('saves a Subgraph shortcut only once a flow is picked, with that flow', () => {
        setUp();
        openEditor(FLOWS);

        startAdding();
        pickAction('Subgraph');
        record({ key: '1', code: 'Digit1', altKey: true });
        expect(saveButton().disabled).toBe(true);

        pickFlow('Support');
        click(saveButton());

        const patch = nextPatch();
        expect(patch.body).toEqual({
            custom_shortcuts: {
                overrides: {},
                custom: [{ action: 'node.subgraph', keys: 'Alt+Digit1', params: { flowId: 34 } }],
            },
        });
        patch.succeed();
    });

    it('saves a new node key as an override', () => {
        setUp();
        openEditor();

        click(buttonNamed('Edit Python Node key'));
        press(keysBox(), { key: 'q', code: 'KeyQ', altKey: true });
        press(keysBox(), { key: 'Enter', code: 'Enter' });

        expect(nodeRow('Python Node')).toBe('Alt Q');
        expect(nextPatch().body).toEqual({
            custom_shortcuts: { custom: [], overrides: { 'node.python': 'Alt+KeyQ' } },
        });
    });

    it('keeps an Additional row the user may not see in what is saved when another row is deleted', () => {
        setUp();
        loadUser([
            { action: 'flow.run', keys: 'Alt+KeyJ' },
            { action: 'node.task', keys: 'Alt+KeyB' },
        ]);
        grantPermissions({ [ResourceCode.Flows]: [ActionCode.Read, ActionCode.Update] });
        openEditor();
        expect(customRows()).toEqual([{ label: 'Task Node', keys: 'Alt B' }]);

        click(buttonNamed('Delete Task Node shortcut'));

        expect(nextPatch().body).toEqual({
            custom_shortcuts: { overrides: {}, custom: [{ action: 'flow.run', keys: 'Alt+KeyJ' }] },
        });
    });

    it('rolls the row back and tells the user when the save fails', () => {
        setUp();
        loadUser([{ action: 'node.agent', keys: 'Alt+KeyB' }]);
        openEditor();

        click(buttonNamed('Edit Agent Node shortcut'));
        record({ key: 'm', code: 'KeyM', altKey: true });
        click(saveButton());

        nextPatch().fail();

        expect(customRows()).toEqual([{ label: 'Agent Node', keys: 'Alt B' }]);
        expect(toasts()).toHaveLength(1);
    });

    it('resets keys to defaults only after confirmation', () => {
        setUp();
        loadSettings({
            custom: [{ action: 'editing.save', keys: 'Alt+KeyC' }],
            overrides: { 'flow.run': 'Alt+KeyR' },
        });
        openEditor();

        click(buttonNamed('Reset to defaults'));
        click(buttonNamed('Cancel', confirmationDialog()));
        expect(flowRow('Run')).toBe('Alt R');

        click(buttonNamed('Reset to defaults'));
        click(buttonNamed('Reset', confirmationDialog()));

        expect(flowRow('Run')).toBe('Ctrl Enter');
        expect(nextPatch().body).toEqual({
            custom_shortcuts: { custom: [{ action: 'editing.save', keys: null }], overrides: {} },
        });
    });

    describe('flow actions the user may not use', () => {
        function pickableFlowActions(): string[] {
            startAdding();
            const options = optionsFor(actionPicker(), '');
            click(buttonNamed('Cancel', editor()!));
            return options.filter((label) => FLOW_LABELS.includes(label));
        }

        function without(...hidden: string[]): string[] {
            return FLOW_LABELS.filter((label) => !hidden.includes(label));
        }

        it.each([
            [
                'no access to files',
                { [ResourceCode.Flows]: [ActionCode.Read, ActionCode.Update, ActionCode.Use, ActionCode.Export] },
                ['Add files'],
            ],
            [
                'no Use on flows',
                {
                    [ResourceCode.Flows]: [ActionCode.Read, ActionCode.Update, ActionCode.Export],
                    [ResourceCode.Files]: [ActionCode.Read],
                },
                ['Run', 'Stop session', 'Get cURL'],
            ],
            [
                'neither Export nor Update on flows',
                { [ResourceCode.Flows]: [ActionCode.Read, ActionCode.Use], [ResourceCode.Files]: [ActionCode.Read] },
                ['Export / Import menu'],
            ],
            [
                'Export without Update on flows',
                {
                    [ResourceCode.Flows]: [ActionCode.Read, ActionCode.Use, ActionCode.Export],
                    [ResourceCode.Files]: [ActionCode.Read],
                },
                [],
            ],
            [
                'Update without Export on flows',
                {
                    [ResourceCode.Flows]: [ActionCode.Read, ActionCode.Update, ActionCode.Use],
                    [ResourceCode.Files]: [ActionCode.Read],
                },
                [],
            ],
        ])(
            'with %s, leaves the actions whose buttons are hidden out of the list and the picker',
            (_user, permissions, hidden) => {
                setUp();
                grantPermissions(permissions);
                openEditor();

                expect(flowRowLabels()).toEqual(without(...hidden));
                expect(pickableFlowActions()).toEqual(without(...hidden));
            }
        );

        it('shows the rows once the permission arrives while the list is open', () => {
            setUp();
            loadUser([{ action: 'flow.add-files', keys: 'Alt+KeyJ' }]);
            grantPermissions({ [ResourceCode.Flows]: [ActionCode.Read, ActionCode.Update, ActionCode.Export] });
            openEditor();
            expect(flowRowLabels()).toEqual(without('Run', 'Stop session', 'Get cURL', 'Add files'));

            grantPermissions(EVERY_FLOW_PERMISSION);
            render();

            expect(flowRowLabels()).toEqual(FLOW_LABELS);
            expect(customRows()).toEqual([{ label: 'Add files', keys: 'Alt J' }]);
        });

        it('treats the key of an action the user cannot see as free, and saving takes it from that action', () => {
            setUp();
            loadUser([]);
            grantPermissions({ [ResourceCode.Flows]: [ActionCode.Read, ActionCode.Update] });
            openEditor();

            startAdding();
            pickAction('Save');
            record({ key: 'u', code: 'KeyU', altKey: true });

            expect(feedback()).toBe('');
            click(saveButton());
            const patch = nextPatch();
            expect(patch.body).toEqual({
                custom_shortcuts: { overrides: {}, custom: [{ action: 'editing.save', keys: 'Alt+KeyU' }] },
            });
            patch.succeed();

            grantPermissions(EVERY_FLOW_PERMISSION);
            render();
            expect(flowRow('Add files')).toBe('Not set');
        });

        it('refuses a key a hidden Additional row holds without naming that row', () => {
            setUp();
            loadUser([{ action: 'flow.add-files', keys: 'Alt+KeyJ' }]);
            grantPermissions({ [ResourceCode.Flows]: [ActionCode.Read, ActionCode.Update] });
            openEditor();

            startAdding();
            pickAction('Save');
            record({ key: 'j', code: 'KeyJ', altKey: true });

            expect(feedback()).toContain('Alt+J');
            expect(feedback()).not.toContain('Add files');
            expect(saveButton().disabled).toBe(true);
        });
    });

    describe('recording keys', () => {
        it.each<[string, KeyboardEventInit[], string]>([
            [
                'the physical key on a Ukrainian layout',
                [{ key: 'Л', code: 'KeyK', altKey: true, shiftKey: true }],
                'Alt+Shift+K',
            ],
            [
                'the next key after a lone modifier press',
                [
                    { key: 'Shift', code: 'ShiftLeft', shiftKey: true },
                    { key: 'B', code: 'KeyB', shiftKey: true },
                ],
                'Shift+B',
            ],
        ])('records %s', (_case, presses, shown) => {
            setUp();
            openEditor();

            startAdding();
            pickAction('Agent Node');
            click(keysBox());
            presses.forEach((init) => press(keysBox(), init));

            expect(text(keysBox())).toContain(shown);
        });

        it('records Alt+, on French AZERTY as the Flow settings key, not the Domain key', () => {
            setUp();
            openEditor();

            startAdding();
            pickAction('Save');
            record({ key: ',', code: 'KeyM', altKey: true });

            expect(feedback()).toContain('Alt+,');
            expect(feedback()).toContain('Flow settings');
        });

        it.each([
            [
                'a key without a modifier',
                false,
                'Agent Node',
                { key: 'q', code: 'KeyQ' },
                'Add a modifier key (Ctrl, Alt or Shift)',
            ],
            [
                'a key without a modifier on a Mac',
                true,
                'Agent Node',
                { key: 'q', code: 'KeyQ' },
                'Add a modifier key (⌘, ⌥ or ⇧)',
            ],
            [
                'the action own built-in key',
                false,
                'Python Node',
                { key: 'P', code: 'KeyP', shiftKey: true },
                "Shift+P is already Python Node's key",
            ],
            [
                'a physical Ctrl key on a Mac',
                true,
                'Agent Node',
                { key: 'k', code: 'KeyK', ctrlKey: true },
                'Use ⌘, ⌥ or ⇧ instead of Ctrl',
            ],
        ] as const)('refuses %s and does not save it', (_case, isMac, action, keys, message) => {
            setUp(isMac);
            openEditor();

            startAdding();
            pickAction(action);
            record(keys);

            expect(feedback()).toBe(message);
            expect(saveButton().disabled).toBe(true);
            press(actionPicker(), { key: 'Enter', code: 'Enter' });
            expect(editor()).not.toBeNull();
        });

        it.each([
            [99, ''],
            [100, 'You can have up to 100 additional shortcuts'],
        ])('with %i additional shortcuts saved, says "%s" about one more', (count, message) => {
            setUp();
            loadUser(Array.from({ length: count }, () => ({ action: 'node.agent', keys: null })));
            openEditor();

            startAdding();
            pickAction('Task Node');
            record({ key: 'y', code: 'KeyY', altKey: true });

            expect(feedback()).toBe(message);
            expect(saveButton().disabled).toBe(message !== '');
        });

        it('keeps Save disabled until an action is picked', () => {
            setUp();
            openEditor();

            startAdding();
            record({ key: 'B', code: 'KeyB', altKey: true });

            expect(saveButton().disabled).toBe(true);
        });
    });

    describe('editing a shortcut', () => {
        it('saves the new action and key in place', () => {
            setUp();
            loadUser([
                { action: 'node.agent', keys: 'Alt+KeyB' },
                { action: 'editing.save', keys: 'Alt+KeyS' },
            ]);
            openEditor();

            click(buttonNamed('Edit Agent Node shortcut'));
            pickAction('Task Node');
            record({ key: 'm', code: 'KeyM', altKey: true });
            click(saveButton());

            const patch = nextPatch();
            expect(patch.body).toEqual({
                custom_shortcuts: {
                    overrides: {},
                    custom: [
                        { action: 'node.task', keys: 'Alt+KeyM' },
                        { action: 'editing.save', keys: 'Alt+KeyS' },
                    ],
                },
            });
            patch.succeed();
        });

        it('can clear the key and save the row without one', () => {
            setUp();
            loadUser([{ action: 'node.agent', keys: 'Alt+KeyB' }]);
            openEditor();

            click(buttonNamed('Edit Agent Node shortcut'));
            click(buttonNamed('Clear keys', editor()!));
            keysBox().blur();
            render();
            click(saveButton());

            const patch = nextPatch();
            expect(patch.body).toEqual({
                custom_shortcuts: { overrides: {}, custom: [{ action: 'node.agent', keys: null }] },
            });
            patch.succeed();
        });

        it('closes the editor of a row the failed save rolled back', () => {
            setUp();
            loadUser([{ action: 'node.agent', keys: 'Alt+KeyB' }]);
            openEditor();

            click(buttonNamed('Edit Agent Node shortcut'));
            record({ key: 'm', code: 'KeyM', altKey: true });
            click(saveButton());
            click(buttonNamed('Edit Agent Node shortcut'));
            expect(editor()).not.toBeNull();

            nextPatch().fail();

            expect(editor()).toBeNull();
            expect(customRows()).toEqual([{ label: 'Agent Node', keys: 'Alt B' }]);
        });
    });

    describe('Subgraph shortcuts', () => {
        it('lists the other flows, not the one being edited, and filters them by name', () => {
            setUp();
            openEditor(FLOWS);

            startAdding();
            pickAction('Subgraph');
            const input = flowPicker()!;

            expect(optionsFor(input, '')).toEqual(['Billing', 'Support']);
            expect(optionsFor(input, 'sup')).toEqual(['Support']);
        });

        it('does not offer Subgraph when no other flow can be picked, but keeps and edits an existing row', () => {
            setUp();
            loadUser([{ action: 'node.subgraph', keys: 'Alt+Digit1', params: { flowId: 99 } }]);
            openEditor([THIS_FLOW]);

            startAdding();
            expect(optionsFor(actionPicker(), 'Subg')).toEqual([]);
            click(buttonNamed('Cancel', editor()!));

            click(buttonNamed('Edit Subgraph: Flow not available shortcut'));
            expect(actionPicker().value).toBe('Subgraph');
        });

        it('still edits and deletes a row whose flow is gone', () => {
            setUp();
            loadUser([
                { action: 'node.subgraph', keys: 'Alt+Digit1', params: { flowId: 99 } },
                { action: 'node.subgraph', keys: 'Alt+Digit2', params: { flowId: 12 } },
            ]);
            openEditor(FLOWS);

            click(buttonNamed('Edit Subgraph: Flow not available shortcut'));
            expect(saveButton().disabled).toBe(true);
            pickFlow('Support');
            click(saveButton());
            nextPatch().succeed();

            click(buttonNamed('Delete Subgraph: Billing shortcut'));
            expect(nextPatch().body).toEqual({
                custom_shortcuts: {
                    overrides: {},
                    custom: [{ action: 'node.subgraph', keys: 'Alt+Digit1', params: { flowId: 34 } }],
                },
            });
        });

        it('moves an edited row to another flow', () => {
            setUp();
            loadUser([{ action: 'node.subgraph', keys: 'Alt+Digit1', params: { flowId: 34 } }]);
            openEditor(FLOWS);

            click(buttonNamed('Edit Subgraph: Support shortcut'));
            expect(flowPicker()!.value).toBe('Support');
            pickFlow('Billing');
            click(saveButton());

            expect(nextPatch().body).toEqual({
                custom_shortcuts: {
                    overrides: {},
                    custom: [{ action: 'node.subgraph', keys: 'Alt+Digit1', params: { flowId: 12 } }],
                },
            });
        });

        it('refuses the key another Subgraph row holds, naming its flow, without firing it', () => {
            setUp();
            const subgraph = vi.fn();
            TestBed.inject(KeymapService).register('node.subgraph', subgraph);
            loadUser([{ action: 'node.subgraph', keys: 'Alt+Digit1', params: { flowId: 12 } }]);
            openEditor(FLOWS);

            startAdding();
            pickAction('Subgraph');
            pickFlow('Support');
            record({ key: '1', code: 'Digit1', altKey: true });

            expect(subgraph).not.toHaveBeenCalled();
            expect(feedback()).toContain('Billing');
            expect(saveButton().disabled).toBe(true);
        });
    });

    describe('node keys', () => {
        function rowMessage(): string {
            const message = rowElementsOf('Nodes')[0]
                .closest('.shortcuts__card')!
                .querySelector('.shortcuts__row-feedback');
            return message ? text(message) : '';
        }

        it('refuses an Additional key for a node row', () => {
            setUp();
            loadUser([{ action: 'node.agent', keys: 'Alt+KeyB' }]);
            openEditor();

            click(buttonNamed('Edit Python Node key'));
            press(keysBox(), { key: 'b', code: 'KeyB', altKey: true });

            expect(feedback()).toContain('Agent Node');
            expect(saveButton().disabled).toBe(true);
        });

        it('can clear a node key, saving it as a key-less override', () => {
            setUp();
            openEditor();

            click(buttonNamed('Edit Python Node key'));
            press(keysBox(), { key: 'Escape', code: 'Escape' });
            click(buttonNamed('Clear keys', editor()!));
            keysBox().blur();
            render();
            click(saveButton());

            expect(nodeRow('Python Node')).toBe('Not set');
            expect(nextPatch().body).toEqual({ custom_shortcuts: { custom: [], overrides: { 'node.python': null } } });
        });

        it('gives a changed node its own key back with its reset button', () => {
            setUp();
            loadSettings({ custom: [], overrides: { 'node.python': 'Alt+KeyQ' } });
            openEditor();

            expect(hasButton('Reset Task Node key')).toBe(false);
            click(buttonNamed('Reset Python Node key'));

            expect(nodeRow('Python Node')).toBe('Shift P');
            expect(nextPatch().body).toEqual({ custom_shortcuts: { custom: [], overrides: {} } });
        });

        it('does not reset a node key whose default an Additional row holds, and says who holds it', () => {
            setUp();
            loadSettings({
                custom: [{ action: 'node.agent', keys: 'Shift+KeyP' }],
                overrides: { 'node.python': 'Alt+KeyQ' },
            });
            openEditor();

            click(buttonNamed('Reset Python Node key'));

            expect(rowMessage()).toContain('Agent Node');
            expect(nodeRow('Python Node')).toBe('Alt Q');
        });
    });
});
