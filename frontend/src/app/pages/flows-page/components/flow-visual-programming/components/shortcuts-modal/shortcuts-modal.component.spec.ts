import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { NgZone } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { ActionCode, GetMeResponse, ResourceCode, ShortcutSettings } from '@shared/models';

import { PLATFORM_IS_MAC } from '../../../../../../core/services/platform-is-mac.token';
import { GetGraphLightRequest } from '../../../../../../features/flows/models/graph.model';
import { ProfileService } from '../../../../../../services/auth/profile.service';
import { ConfigService } from '../../../../../../services/config';
import { ToastMessage, ToastService } from '../../../../../../services/notifications';
import { KeymapService } from '../../../../../../visual-programming/services/keymap.service';
import { grantPermissions } from '../../../../../../visual-programming/utils/testing/permissions.fixture';
import { ShortcutsModalComponent } from './shortcuts-modal.component';

const PROFILE_URL = '/api/profile/';

const BASE_USER: GetMeResponse = {
    id: 7,
    email: 'jane@example.com',
    display_name: 'Jane Doe',
    is_superadmin: false,
    is_active: true,
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
    memberships: [],
    active_organization_id: 3,
    active_permissions: null,
    avatar_url: null,
    completed_tours: ['quick-start'],
    custom_shortcuts: { overrides: {}, custom: [] },
};

/** Every permission a flow toolbar button checks, so every Flow actions row shows. */
const EVERY_FLOW_PERMISSION: Partial<Record<ResourceCode, ActionCode[]>> = {
    [ResourceCode.Flows]: [ActionCode.Read, ActionCode.Update, ActionCode.Use, ActionCode.Export],
    [ResourceCode.Files]: [ActionCode.Read],
};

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

type CustomRow = ShortcutSettings['custom'][number];

class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

describe('ShortcutsModalComponent', () => {
    let fixture: ComponentFixture<ShortcutsModalComponent>;
    let httpMock: HttpTestingController;
    let toasts: ToastMessage[];
    let platformIsMac: boolean;

    let frames = new Map<number, FrameRequestCallback>();
    let lastFrameId = 0;

    beforeEach(() => {
        platformIsMac = false;
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        frames = new Map();
        vi.stubGlobal('requestAnimationFrame', (callback: FrameRequestCallback) => {
            lastFrameId += 1;
            frames.set(lastFrameId, callback);
            return lastFrameId;
        });
        vi.stubGlobal('cancelAnimationFrame', (id: number) => frames.delete(id));
        TestBed.configureTestingModule({
            imports: [ShortcutsModalComponent],
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: '/api/' } as unknown as ConfigService },
                { provide: PLATFORM_IS_MAC, useFactory: () => platformIsMac },
            ],
        });
        httpMock = TestBed.inject(HttpTestingController);
        grantPermissions(EVERY_FLOW_PERMISSION);
        toasts = [];
        TestBed.inject(ToastService).toasts$.subscribe((current) => (toasts = current));
    });

    afterEach(() => {
        try {
            httpMock.verify();
        } finally {
            TestBed.resetTestingModule();
            vi.unstubAllGlobals();
        }
    });

    function loadSettings(settings: Partial<ShortcutSettings>): void {
        TestBed.inject(ProfileService).getCurrentUser().subscribe();
        httpMock.expectOne({ method: 'GET', url: PROFILE_URL }).flush({ ...BASE_USER, custom_shortcuts: settings });
    }

    function loadUser(custom: CustomRow[]): void {
        loadSettings({ custom });
    }

    function openModal(flows?: GetGraphLightRequest[]): void {
        fixture = TestBed.createComponent(ShortcutsModalComponent);
        fixture.componentRef.setInput('open', true);
        fixture.componentRef.setInput('pos', { top: 10, left: 10 });
        if (flows) {
            fixture.componentRef.setInput('flows', flows);
            fixture.componentRef.setInput('currentFlowId', THIS_FLOW.id);
        }
        render();
    }

    function render(): void {
        const zone = TestBed.inject(NgZone);
        zone.run(() => {
            fixture.detectChanges();
            TestBed.tick();
        });
        for (let round = 0; round < 5 && frames.size > 0; round++) {
            const due = [...frames.values()];
            frames.clear();
            zone.run(() => {
                due.forEach((callback) => callback(0));
                fixture.detectChanges();
                TestBed.tick();
            });
        }
    }

    function nextPatch(): { body: unknown; succeed: () => void; fail: () => void } {
        const request = httpMock.expectOne({ method: 'PATCH', url: PROFILE_URL });
        const body = request.request.body as { custom_shortcuts: ShortcutSettings };
        return {
            body,
            succeed: () => {
                request.flush({ ...BASE_USER, custom_shortcuts: body.custom_shortcuts });
                render();
            },
            fail: () => {
                request.flush(
                    { type: 'server_error', errors: [{ code: 'unknown', detail: 'boom', attr: null, context: null }] },
                    { status: 500, statusText: 'Server Error' }
                );
                render();
            },
        };
    }

    function text(element: Element): string {
        return (element.textContent ?? '').replace(/\s+/g, ' ').trim();
    }

    function root(): HTMLElement {
        return fixture.nativeElement;
    }

    function rowElementsOf(sectionTitle: string): Element[] {
        const card = Array.from(root().querySelectorAll('.shortcuts__card')).find(
            (candidate) => text(candidate.querySelector('.shortcuts__card-title')!) === sectionTitle
        );
        if (!card) throw new Error(`No "${sectionTitle}" section rendered`);
        return Array.from(card.querySelectorAll('.shortcuts__row'));
    }

    function keysOf(sectionTitle: string, label: string): string {
        const row = rowElementsOf(sectionTitle).find(
            (candidate) => text(candidate.querySelector('.shortcuts__label')!) === label
        )!;
        return text(row.querySelector('.shortcuts__keys')!);
    }

    function customRows(): { label: string; keys: string }[] {
        return rowElementsOf('Additional').map((row) => ({
            label: text(row.querySelector('.shortcuts__label')!),
            keys: text(row.querySelector('.shortcuts__keys')!),
        }));
    }

    function buttonNamed(name: string, container: Element = root()): HTMLButtonElement {
        const button = Array.from(container.querySelectorAll('button')).find(
            (candidate) => (candidate.getAttribute('aria-label') ?? text(candidate)) === name
        );
        if (!button) throw new Error(`No "${name}" button rendered`);
        return button;
    }

    function click(button: HTMLElement): void {
        button.click();
        render();
    }

    function editor(): HTMLElement | null {
        return root().querySelector('app-shortcut-editor');
    }

    function keysBox(): HTMLButtonElement {
        return editor()!.querySelector('.shortcut-editor__recorder')!;
    }

    function saveButton(): HTMLButtonElement {
        return buttonNamed('Save', editor()!);
    }

    function pickFrom(input: HTMLInputElement, options: Element, label: string): void {
        input.focus();
        input.value = label.slice(0, 3);
        input.dispatchEvent(new Event('input'));
        render();
        const option = Array.from(options.querySelectorAll('[role="option"]')).find(
            (candidate) => text(candidate) === label
        );
        if (!option) throw new Error(`No "${label}" option in the picker`);
        (option as HTMLElement).click();
        render();
    }

    function pickAction(label: string): void {
        pickFrom(editor()!.querySelector<HTMLInputElement>('input[role="combobox"]')!, editor()!, label);
    }

    function pickFlow(name: string): void {
        const input = editor()!.querySelectorAll<HTMLInputElement>('input[role="combobox"]')[1];
        pickFrom(input, input.parentElement!, name);
    }

    function confirmationDialog(): Element {
        return [...document.querySelectorAll('app-confirmation-dialog')].at(-1)!;
    }

    function press(target: HTMLElement, init: KeyboardEventInit): void {
        target.dispatchEvent(new KeyboardEvent('keydown', { bubbles: true, cancelable: true, ...init }));
        render();
    }

    function record(init: KeyboardEventInit): void {
        click(keysBox());
        press(keysBox(), init);
    }

    it("adds a shortcut on a node's key, saves it and leaves that node without a key", () => {
        const pythonNode = vi.fn();
        TestBed.inject(KeymapService).register('node.python', pythonNode);
        openModal();

        click(buttonNamed('Add shortcut'));
        pickAction('Agent Node');
        record({ key: 'P', code: 'KeyP', shiftKey: true });
        expect(pythonNode).not.toHaveBeenCalled();
        click(saveButton());

        expect(customRows()).toEqual([{ label: 'Agent Node', keys: 'Shift P' }]);
        expect(keysOf('Nodes', 'Python Node')).toBe('Not set');
        const patch = nextPatch();
        expect(patch.body).toEqual({
            custom_shortcuts: { overrides: {}, custom: [{ action: 'node.agent', keys: 'Shift+KeyP' }] },
        });
        patch.succeed();
    });

    it('saves a Subgraph shortcut only once a flow is picked, with that flow', () => {
        openModal(FLOWS);

        click(buttonNamed('Add shortcut'));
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
        openModal();

        click(buttonNamed('Edit Python Node key'));
        press(keysBox(), { key: 'q', code: 'KeyQ', altKey: true });
        press(keysBox(), { key: 'Enter', code: 'Enter' });

        expect(keysOf('Nodes', 'Python Node')).toBe('Alt Q');
        expect(nextPatch().body).toEqual({
            custom_shortcuts: { custom: [], overrides: { 'node.python': 'Alt+KeyQ' } },
        });
    });

    it('keeps an Additional row the user may not see in what is saved when another row is deleted', () => {
        loadUser([
            { action: 'flow.run', keys: 'Alt+KeyJ' },
            { action: 'node.task', keys: 'Alt+KeyB' },
        ]);
        grantPermissions({ [ResourceCode.Flows]: [ActionCode.Read, ActionCode.Update] });
        openModal();
        expect(customRows()).toEqual([{ label: 'Task Node', keys: 'Alt B' }]);

        click(buttonNamed('Delete Task Node shortcut'));

        expect(nextPatch().body).toEqual({
            custom_shortcuts: { overrides: {}, custom: [{ action: 'flow.run', keys: 'Alt+KeyJ' }] },
        });
    });

    it('rolls the row back and tells the user when the save fails', () => {
        loadUser([{ action: 'node.agent', keys: 'Alt+KeyB' }]);
        openModal();

        click(buttonNamed('Edit Agent Node shortcut'));
        record({ key: 'm', code: 'KeyM', altKey: true });
        click(saveButton());

        nextPatch().fail();

        expect(customRows()).toEqual([{ label: 'Agent Node', keys: 'Alt B' }]);
        expect(toasts.map((toast) => toast.message)).toEqual(['Could not save shortcut']);
    });

    it('resets keys to defaults only after confirmation', () => {
        loadSettings({
            custom: [{ action: 'editing.save', keys: 'Alt+KeyC' }],
            overrides: { 'flow.run': 'Alt+KeyR' },
        });
        openModal();

        click(buttonNamed('Reset to defaults'));
        click(buttonNamed('Cancel', confirmationDialog()));
        expect(keysOf('Flow actions', 'Run')).toBe('Alt R');

        click(buttonNamed('Reset to defaults'));
        click(buttonNamed('Reset', confirmationDialog()));

        expect(keysOf('Flow actions', 'Run')).toBe('Ctrl Enter');
        expect(nextPatch().body).toEqual({
            custom_shortcuts: { custom: [{ action: 'editing.save', keys: null }], overrides: {} },
        });
    });

    function actionPicker(): HTMLInputElement {
        return editor()!.querySelector<HTMLInputElement>('input[role="combobox"]')!;
    }

    function flowPicker(): HTMLInputElement | null {
        const pickers = editor()!.querySelectorAll<HTMLInputElement>('input[role="combobox"]');
        return pickers.length > 1 ? pickers[1] : null;
    }

    function feedback(): string {
        const message = editor()!.querySelector('.shortcut-editor__feedback');
        return message ? text(message) : '';
    }

    function hasButton(name: string, container: Element = root()): boolean {
        return Array.from(container.querySelectorAll('button')).some(
            (candidate) => (candidate.getAttribute('aria-label') ?? text(candidate)) === name
        );
    }

    function optionsFor(input: HTMLInputElement, options: Element, query: string): string[] {
        input.focus();
        input.value = query;
        input.dispatchEvent(new Event('input'));
        render();
        return Array.from(options.querySelectorAll('[role="option"]'), text);
    }

    function flowRowLabels(): string[] {
        return rowElementsOf('Flow actions').map((row) => text(row.querySelector('.shortcuts__label')!));
    }

    describe('flow actions the user may not use', () => {
        function pickableFlowActions(): string[] {
            click(buttonNamed('Add shortcut'));
            const options = optionsFor(actionPicker(), editor()!, '');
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
                grantPermissions(permissions);
                openModal();

                expect(flowRowLabels()).toEqual(without(...hidden));
                expect(pickableFlowActions()).toEqual(without(...hidden));
            }
        );

        it('shows the rows once the permission arrives while the list is open', () => {
            loadUser([{ action: 'flow.add-files', keys: 'Alt+KeyJ' }]);
            grantPermissions({ [ResourceCode.Flows]: [ActionCode.Read, ActionCode.Update, ActionCode.Export] });
            openModal();
            expect(flowRowLabels()).toEqual(without('Run', 'Stop session', 'Get cURL', 'Add files'));

            grantPermissions(EVERY_FLOW_PERMISSION);
            render();

            expect(flowRowLabels()).toEqual(FLOW_LABELS);
            expect(customRows()).toEqual([{ label: 'Add files', keys: 'Alt J' }]);
        });

        it('treats the key of an action the user cannot see as free, and saving takes it from that action', () => {
            loadUser([]);
            grantPermissions({ [ResourceCode.Flows]: [ActionCode.Read, ActionCode.Update] });
            openModal();

            click(buttonNamed('Add shortcut'));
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
            expect(keysOf('Flow actions', 'Add files')).toBe('Not set');
        });

        it('refuses a key a hidden Additional row holds without naming that row', () => {
            loadUser([{ action: 'flow.add-files', keys: 'Alt+KeyJ' }]);
            grantPermissions({ [ResourceCode.Flows]: [ActionCode.Read, ActionCode.Update] });
            openModal();

            click(buttonNamed('Add shortcut'));
            pickAction('Save');
            record({ key: 'j', code: 'KeyJ', altKey: true });

            expect(feedback()).toContain('Alt+J');
            expect(feedback()).not.toContain('Add files');
            expect(saveButton().disabled).toBe(true);
        });
    });

    it('keeps keys pressed in the popover from reaching the canvas', () => {
        const undo = vi.fn();
        const deleteNodes = vi.fn();
        const keymap = TestBed.inject(KeymapService);
        keymap.register('editing.undo', undo);
        keymap.register('editing.delete', deleteNodes);
        loadUser([{ action: 'node.agent', keys: 'Alt+KeyB' }]);
        openModal();
        click(buttonNamed('Delete Agent Node shortcut'));
        nextPatch().succeed();
        const focused = document.activeElement as HTMLElement;

        press(focused, { key: 'z', code: 'KeyZ', ctrlKey: true });
        press(focused, { key: 'Delete', code: 'Delete' });

        expect(undo).not.toHaveBeenCalled();
        expect(deleteNodes).not.toHaveBeenCalled();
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
            openModal();

            click(buttonNamed('Add shortcut'));
            pickAction('Agent Node');
            click(keysBox());
            presses.forEach((init) => press(keysBox(), init));

            expect(text(keysBox())).toContain(shown);
        });

        it('records Alt+, on French AZERTY as the Flow settings key, not the Domain key', () => {
            openModal();

            click(buttonNamed('Add shortcut'));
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
            platformIsMac = isMac;
            openModal();

            click(buttonNamed('Add shortcut'));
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
            loadUser(Array.from({ length: count }, () => ({ action: 'node.agent', keys: null })));
            openModal();

            click(buttonNamed('Add shortcut'));
            pickAction('Task Node');
            record({ key: 'y', code: 'KeyY', altKey: true });

            expect(feedback()).toBe(message);
            expect(saveButton().disabled).toBe(message !== '');
        });

        it('keeps Save disabled until an action is picked', () => {
            openModal();

            click(buttonNamed('Add shortcut'));
            record({ key: 'B', code: 'KeyB', altKey: true });

            expect(saveButton().disabled).toBe(true);
        });
    });

    describe('editing a shortcut', () => {
        it('saves the new action and key in place', () => {
            loadUser([
                { action: 'node.agent', keys: 'Alt+KeyB' },
                { action: 'editing.save', keys: 'Alt+KeyS' },
            ]);
            openModal();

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
            loadUser([{ action: 'node.agent', keys: 'Alt+KeyB' }]);
            openModal();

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
            loadUser([{ action: 'node.agent', keys: 'Alt+KeyB' }]);
            openModal();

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
            openModal(FLOWS);

            click(buttonNamed('Add shortcut'));
            pickAction('Subgraph');
            const input = flowPicker()!;

            expect(optionsFor(input, input.parentElement!, '')).toEqual(['Billing', 'Support']);
            expect(optionsFor(input, input.parentElement!, 'sup')).toEqual(['Support']);
        });

        it('does not offer Subgraph when no other flow can be picked, but keeps and edits an existing row', () => {
            loadUser([{ action: 'node.subgraph', keys: 'Alt+Digit1', params: { flowId: 99 } }]);
            openModal([THIS_FLOW]);

            click(buttonNamed('Add shortcut'));
            expect(optionsFor(actionPicker(), editor()!, 'Subg')).toEqual([]);
            click(buttonNamed('Cancel', editor()!));

            click(buttonNamed('Edit Subgraph: Flow not available shortcut'));
            expect(actionPicker().value).toBe('Subgraph');
        });

        it('still edits and deletes a row whose flow is gone', () => {
            loadUser([
                { action: 'node.subgraph', keys: 'Alt+Digit1', params: { flowId: 99 } },
                { action: 'node.subgraph', keys: 'Alt+Digit2', params: { flowId: 12 } },
            ]);
            openModal(FLOWS);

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
            loadUser([{ action: 'node.subgraph', keys: 'Alt+Digit1', params: { flowId: 34 } }]);
            openModal(FLOWS);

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
            const subgraph = vi.fn();
            TestBed.inject(KeymapService).register('node.subgraph', subgraph);
            loadUser([{ action: 'node.subgraph', keys: 'Alt+Digit1', params: { flowId: 12 } }]);
            openModal(FLOWS);

            click(buttonNamed('Add shortcut'));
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
            loadUser([{ action: 'node.agent', keys: 'Alt+KeyB' }]);
            openModal();

            click(buttonNamed('Edit Python Node key'));
            press(keysBox(), { key: 'b', code: 'KeyB', altKey: true });

            expect(feedback()).toContain('Agent Node');
            expect(saveButton().disabled).toBe(true);
        });

        it('can clear a node key, saving it as a key-less override', () => {
            openModal();

            click(buttonNamed('Edit Python Node key'));
            press(keysBox(), { key: 'Escape', code: 'Escape' });
            click(buttonNamed('Clear keys', editor()!));
            keysBox().blur();
            render();
            click(saveButton());

            expect(keysOf('Nodes', 'Python Node')).toBe('Not set');
            expect(nextPatch().body).toEqual({ custom_shortcuts: { custom: [], overrides: { 'node.python': null } } });
        });

        it('gives a changed node its own key back with its reset button', () => {
            loadSettings({ custom: [], overrides: { 'node.python': 'Alt+KeyQ' } });
            openModal();

            expect(hasButton('Reset Task Node key')).toBe(false);
            click(buttonNamed('Reset Python Node key'));

            expect(keysOf('Nodes', 'Python Node')).toBe('Shift P');
            expect(nextPatch().body).toEqual({ custom_shortcuts: { custom: [], overrides: {} } });
        });

        it('does not reset a node key whose default an Additional row holds, and says who holds it', () => {
            loadSettings({
                custom: [{ action: 'node.agent', keys: 'Shift+KeyP' }],
                overrides: { 'node.python': 'Alt+KeyQ' },
            });
            openModal();

            click(buttonNamed('Reset Python Node key'));

            expect(rowMessage()).toContain('Agent Node');
            expect(keysOf('Nodes', 'Python Node')).toBe('Alt Q');
        });
    });
});
