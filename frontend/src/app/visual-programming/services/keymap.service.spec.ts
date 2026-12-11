import { Dialog } from '@angular/cdk/dialog';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { Component } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { DEFAULT_USER_PREFERENCES, GetMeResponse, ShortcutParams, ShortcutSettings } from '@shared/models';

import { PLATFORM_IS_MAC } from '../../core/services/platform-is-mac.token';
import { ProfileService } from '../../services/auth/profile.service';
import { ConfigService } from '../../services/config';
import { ToastMessage, ToastService } from '../../services/notifications';
import { chordFromEvent } from '../core/keymap/key-chord.util';
import { KeymapService } from './keymap.service';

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
    custom_shortcuts: { custom: [], overrides: {} },
    preferences: DEFAULT_USER_PREFERENCES,
};

describe('KeymapService', () => {
    let httpMock: HttpTestingController;
    let profile: ProfileService;
    let toasts: ToastMessage[];
    const attached: HTMLElement[] = [];

    function setUp(isMac = false): void {
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: '/api/' } as unknown as ConfigService },
                { provide: PLATFORM_IS_MAC, useValue: isMac },
            ],
        });
        httpMock = TestBed.inject(HttpTestingController);
        profile = TestBed.inject(ProfileService);
        toasts = [];
        TestBed.inject(ToastService).toasts$.subscribe((current) => (toasts = current));
    }

    function keymap(): KeymapService {
        return TestBed.inject(KeymapService);
    }

    type CustomRow = readonly [string, string | null];

    function shortcutSettings(...custom: readonly CustomRow[]): ShortcutSettings {
        return { custom: custom.map(([action, keys]) => ({ action, keys })), overrides: {} };
    }

    function loadUser(...custom: readonly CustomRow[]): void {
        profile.getCurrentUser().subscribe();
        httpMock
            .expectOne({ method: 'GET', url: PROFILE_URL })
            .flush({ ...BASE_USER, custom_shortcuts: shortcutSettings(...custom) });
    }

    function nextPatch(): { body: unknown; succeed: () => void; fail: () => void } {
        const request = httpMock.expectOne({ method: 'PATCH', url: PROFILE_URL });
        const body = request.request.body as { custom_shortcuts: ShortcutSettings };
        return {
            body,
            succeed: () => request.flush({ ...BASE_USER, custom_shortcuts: body.custom_shortcuts }),
            fail: () =>
                request.flush(
                    { type: 'server_error', errors: [{ code: 'error', detail: 'boom', attr: null, context: null }] },
                    { status: 500, statusText: 'Server Error' }
                ),
        };
    }

    function attach<T extends HTMLElement>(element: T): T {
        document.body.appendChild(element);
        attached.push(element);
        return element;
    }

    function press(init: KeyboardEventInit): KeyboardEvent {
        const event = new KeyboardEvent('keydown', { bubbles: true, cancelable: true, ...init });
        window.dispatchEvent(event);
        return event;
    }

    function pressOn(target: HTMLElement, init: KeyboardEventInit): KeyboardEvent {
        const event = new KeyboardEvent('keydown', { bubbles: true, cancelable: true, ...init });
        target.dispatchEvent(event);
        return event;
    }

    function buttonInside(containerTag: string, containerClass?: string): HTMLButtonElement {
        const container = attach(document.createElement(containerTag));
        if (containerClass) container.classList.add(containerClass);
        const button = document.createElement('button');
        container.appendChild(button);
        return button;
    }

    /**
     * Focuses the button as a Tab does. jsdom gives a focused element :focus-visible only for some focus origins,
     * so the button reports it the way a browser does after keyboard navigation.
     */
    function keyboardFocused(element: HTMLButtonElement): HTMLButtonElement {
        element.focus();
        const matches = element.matches.bind(element);
        vi.spyOn(element, 'matches').mockImplementation(
            (selector: string) =>
                (selector === ':focus-visible' && document.activeElement === element) || matches(selector)
        );
        return element;
    }

    afterEach(() => {
        attached.splice(0).forEach((element) => element.remove());
        window.getSelection()?.removeAllRanges();
        try {
            httpMock.verify();
        } finally {
            TestBed.resetTestingModule();
        }
    });

    describe('custom shortcuts', () => {
        beforeEach(() => setUp());

        it('rejects a reserved or taken key without saving, then PATCHes the whole list without unknown actions and fires on the new key', () => {
            loadUser(['action.from-a-newer-version', 'Alt+KeyN'], ['editing.undo', 'Alt+KeyU']);

            expect(keymap().addCustom('node.agent', 'Mod+KeyC')).toMatchObject({ rejection: 'reserved' });
            expect(keymap().addCustom('editing.save', 'Mod+KeyS')).toMatchObject({
                rejection: 'taken',
                takenBy: { action: 'editing.save', source: 'default' },
            });
            expect(keymap().addCustom('node.agent', 'Alt+KeyU')).toMatchObject({
                rejection: 'taken',
                takenBy: { action: 'editing.undo', source: 'custom' },
            });
            expect(keymap().addCustom('node.subgraph', 'Alt+Digit1')).toMatchObject({ rejection: 'params' });
            httpMock.expectNone({ method: 'PATCH' });

            expect(keymap().addCustom('editing.save', 'Alt+KeyO')).toMatchObject({ accepted: true, displaces: null });

            const patch = nextPatch();
            expect(patch.body).toEqual({
                custom_shortcuts: shortcutSettings(['editing.undo', 'Alt+KeyU'], ['editing.save', 'Alt+KeyO']),
            });
            patch.succeed();
            const save = vi.fn();
            keymap().register('editing.save', save);
            press({ code: 'KeyO', altKey: true });
            press({ code: 'KeyS', ctrlKey: true });
            expect(save).toHaveBeenCalledTimes(2);
        });

        it('a failed save restores the rows and tells the user', () => {
            loadUser(['editing.undo', 'Alt+KeyU']);
            const [undo] = keymap().customShortcuts();

            keymap().addCustom('editing.save', 'Alt+KeyS');
            nextPatch().fail();

            expect(keymap().customShortcuts()).toEqual([undo]);
            expect(keymap().bindings().get('editing.save')).toEqual(['Mod+KeyS']);
            expect(toasts.map((toast) => toast.type)).toEqual(['error']);
        });

        it('updateCustom changes the row in place, keeps its id and can clear its key', () => {
            loadUser(['editing.undo', 'Alt+KeyU'], ['editing.save', 'Alt+KeyS']);
            const [undo, save] = keymap().customShortcuts();

            expect(keymap().updateCustom(undo.id, { chord: 'Alt+KeyZ' })).toEqual({ accepted: true, displaces: null });
            const first = nextPatch();
            expect(first.body).toEqual({
                custom_shortcuts: shortcutSettings(['editing.undo', 'Alt+KeyZ'], ['editing.save', 'Alt+KeyS']),
            });
            first.succeed();

            expect(keymap().updateCustom(save.id, { action: 'editing.redo', chord: null })).toMatchObject({
                accepted: true,
            });
            expect(nextPatch().body).toEqual({
                custom_shortcuts: shortcutSettings(['editing.undo', 'Alt+KeyZ'], ['editing.redo', null]),
            });
            expect(
                keymap()
                    .customShortcuts()
                    .map((row) => row.id)
            ).toEqual([undo.id, save.id]);
        });

        it('removeCustom drops the row and gives the node its key back', () => {
            loadUser(['node.task', 'Shift+KeyP']);

            keymap().removeCustom(keymap().customShortcuts()[0].id);

            expect(keymap().bindings().get('node.python')).toEqual(['Shift+KeyP']);
            expect(nextPatch().body).toEqual({ custom_shortcuts: shortcutSettings() });
        });

        it('keeps a stored row whose key no longer works and saves it without a key', () => {
            loadUser(['node.agent', 'Mod+KeyV']);

            expect(
                keymap()
                    .customShortcuts()
                    .map((row) => [row.action, row.chord])
            ).toEqual([['node.agent', null]]);
            keymap().addCustom('editing.save', 'Alt+KeyS');

            expect(nextPatch().body).toEqual({
                custom_shortcuts: shortcutSettings(['node.agent', null], ['editing.save', 'Alt+KeyS']),
            });
        });

        it('does not crash on a stored value in an older shape', () => {
            profile.getCurrentUser().subscribe();
            httpMock
                .expectOne({ method: 'GET', url: PROFILE_URL })
                .flush({ ...BASE_USER, custom_shortcuts: { 'node.agent': 'Shift+KeyB' } });

            expect(keymap().bindings().get('node.agent')).toEqual(['Shift+KeyA']);
            expect(keymap().customShortcuts()).toEqual([]);
        });

        it('keeps the ids of untouched rows and answers "missing" for a row a failed save took back', () => {
            loadUser(['editing.undo', 'Alt+KeyU'], ['editing.save', 'Alt+KeyS']);
            const [undo, save] = keymap().customShortcuts();

            keymap().updateCustom(save.id, { chord: 'Alt+KeyD' });
            nextPatch().fail();

            const rows = keymap().customShortcuts();
            expect(rows.map((row) => [row.action, row.chord])).toEqual([
                ['editing.undo', 'Alt+KeyU'],
                ['editing.save', 'Alt+KeyS'],
            ]);
            expect(rows[0].id).toBe(undo.id);
            expect(keymap().updateCustom(save.id, { chord: 'Alt+KeyF' })).toEqual({
                accepted: false,
                rejection: 'missing',
                takenBy: null,
            });
            expect(
                keymap().checkChord('Alt+KeyF', { action: 'editing.save', customShortcutId: save.id })
            ).toMatchObject({ rejection: 'missing' });
            keymap().removeCustom(save.id);
            httpMock.expectNone({ method: 'PATCH' });
        });

        it('keeps both edits when an earlier save fails but a later one carrying them succeeds', () => {
            loadUser();

            keymap().addCustom('editing.save', 'Alt+KeyS');
            keymap().addCustom('editing.undo', 'Alt+KeyU');
            nextPatch().fail();
            const second = nextPatch();
            expect(second.body).toEqual({
                custom_shortcuts: shortcutSettings(['editing.save', 'Alt+KeyS'], ['editing.undo', 'Alt+KeyU']),
            });
            second.succeed();

            expect(keymap().customShortcuts()).toHaveLength(2);
            expect(toasts).toEqual([]);
        });

        it('rolls every queued edit back, reporting once, when the last queued save fails too', () => {
            loadUser();

            keymap().addCustom('editing.save', 'Alt+KeyS');
            keymap().addCustom('editing.undo', 'Alt+KeyU');
            nextPatch().fail();
            nextPatch().fail();

            expect(keymap().customShortcuts()).toEqual([]);
            expect(toasts).toHaveLength(1);
        });

        it('a profile reload that lands while a save is pending does not undo the edit', () => {
            loadUser();

            keymap().addCustom('editing.save', 'Alt+KeyS');
            const patch = nextPatch();
            loadUser();
            expect(keymap().bindings().get('editing.save')).toEqual(['Mod+KeyS', 'Alt+KeyS']);

            patch.succeed();
            expect(keymap().bindings().get('editing.save')).toEqual(['Mod+KeyS', 'Alt+KeyS']);
        });

        it('does not count the edited row as holding its own key', () => {
            loadUser(['editing.undo', 'Alt+KeyU']);
            const [undo] = keymap().customShortcuts();

            expect(keymap().checkChord('Alt+KeyU', { action: 'editing.redo', customShortcutId: undo.id })).toEqual({
                accepted: true,
                displaces: null,
            });
        });

        it('rolls a failed reset back', () => {
            loadUser(['node.task', 'Shift+KeyP']);

            keymap().resetToDefaults();
            nextPatch().fail();

            expect(keymap().bindings().get('node.task')).toEqual(['Shift+KeyT', 'Shift+KeyP']);
            expect(keymap().unboundIds().has('node.python')).toBe(true);
        });

        it('resets one node key with a PATCH that drops only its override', () => {
            profile.getCurrentUser().subscribe();
            httpMock.expectOne({ method: 'GET', url: PROFILE_URL }).flush({
                ...BASE_USER,
                custom_shortcuts: { custom: [], overrides: { 'node.python': 'Alt+KeyQ', 'node.task': null } },
            });

            expect(keymap().resetKeyOverride('node.python')).toEqual({ accepted: true, displaces: null });

            expect(nextPatch().body).toEqual({ custom_shortcuts: { custom: [], overrides: { 'node.task': null } } });
            expect(keymap().builtInBindings().get('node.python')).toEqual(['Shift+KeyP']);
        });

        it('refuses to reset a node key whose default an Additional row holds, without saving', () => {
            profile.getCurrentUser().subscribe();
            httpMock.expectOne({ method: 'GET', url: PROFILE_URL }).flush({
                ...BASE_USER,
                custom_shortcuts: {
                    custom: [{ action: 'node.agent', keys: 'Shift+KeyP' }],
                    overrides: { 'node.python': 'Alt+KeyQ' },
                },
            });

            expect(keymap().resetKeyOverride('node.python')).toMatchObject({
                accepted: false,
                rejection: 'taken',
                takenBy: { action: 'node.agent', source: 'custom' },
            });
            httpMock.expectNone({ method: 'PATCH' });
        });

        it('hands each Subgraph key the flow of its own row', () => {
            profile.getCurrentUser().subscribe();
            httpMock.expectOne({ method: 'GET', url: PROFILE_URL }).flush({
                ...BASE_USER,
                custom_shortcuts: {
                    custom: [
                        { action: 'node.subgraph', keys: 'Alt+Digit1', params: { flowId: 12 } },
                        { action: 'node.subgraph', keys: 'Alt+Digit2', params: { flowId: 34 } },
                    ],
                },
            });
            const received: (ShortcutParams | null)[] = [];
            keymap().register('node.subgraph', (_event, match) => received.push(match.params));

            press({ code: 'Digit2', key: '2', altKey: true });
            press({ code: 'Digit1', key: '1', altKey: true });

            expect(received).toEqual([{ flowId: 34 }, { flowId: 12 }]);
        });

        it('saves the flow of an added Subgraph row and keeps it when only the key is edited', () => {
            loadUser(['editing.save', 'Alt+KeyS']);

            const added = keymap().addCustom('node.subgraph', 'Alt+Digit1', { flowId: 12 });
            const first = nextPatch();
            expect(first.body).toEqual({
                custom_shortcuts: {
                    overrides: {},
                    custom: [
                        { action: 'editing.save', keys: 'Alt+KeyS' },
                        { action: 'node.subgraph', keys: 'Alt+Digit1', params: { flowId: 12 } },
                    ],
                },
            });
            first.succeed();

            keymap().updateCustom(added.accepted ? added.customShortcutId : '', { chord: 'Alt+Digit2' });

            expect(nextPatch().body).toEqual({
                custom_shortcuts: {
                    overrides: {},
                    custom: [
                        { action: 'editing.save', keys: 'Alt+KeyS' },
                        { action: 'node.subgraph', keys: 'Alt+Digit2', params: { flowId: 12 } },
                    ],
                },
            });
        });

        it('gives a node a new key, PATCHes the override next to the custom rows and fires on it instead of the old key', () => {
            loadUser(['editing.save', 'Alt+KeyS']);
            const python = vi.fn();
            keymap().register('node.python', python);

            expect(keymap().setKeyOverride('node.python', 'Alt+KeyQ')).toEqual({ accepted: true, displaces: null });

            expect(nextPatch().body).toEqual({
                custom_shortcuts: {
                    custom: [{ action: 'editing.save', keys: 'Alt+KeyS' }],
                    overrides: { 'node.python': 'Alt+KeyQ' },
                },
            });
            press({ code: 'KeyQ', key: 'q', altKey: true });
            press({ code: 'KeyP', key: 'P', shiftKey: true });
            expect(python).toHaveBeenCalledOnce();
        });

        it('reset to defaults clears overrides and the keys of rows on node base keys in one PATCH, keeping unique keys', () => {
            profile.getCurrentUser().subscribe();
            httpMock.expectOne({ method: 'GET', url: PROFILE_URL }).flush({
                ...BASE_USER,
                custom_shortcuts: {
                    custom: [
                        { action: 'node.task', keys: 'Shift+KeyP' },
                        { action: 'editing.save', keys: 'Alt+KeyO' },
                        { action: 'editing.undo', keys: 'Shift+KeyA' },
                    ],
                    overrides: { 'node.python': 'Alt+KeyQ' },
                },
            });

            keymap().resetToDefaults();

            expect(keymap().bindings().get('node.python')).toEqual(['Shift+KeyP']);
            expect(keymap().bindings().get('node.agent')).toEqual(['Shift+KeyA']);
            expect(nextPatch().body).toEqual({
                custom_shortcuts: shortcutSettings(
                    ['node.task', null],
                    ['editing.save', 'Alt+KeyO'],
                    ['editing.undo', null]
                ),
            });
        });
    });

    describe('dispatch', () => {
        beforeEach(() => setUp());

        it('deletes nodes only from the canvas, never from a text field, the side panel or a keyboard-focused button', () => {
            const deleteNodes = vi.fn();
            keymap().register('editing.delete', deleteNodes);
            const toolbarButton = keyboardFocused(buttonInside('div'));

            const onButton = pressOn(toolbarButton, { code: 'Delete' });
            pressOn(toolbarButton, { code: 'Backspace' });
            pressOn(buttonInside('app-node-panel-shell'), { code: 'Delete' });
            pressOn(attach(document.createElement('input')), { code: 'Backspace' });

            expect(deleteNodes).not.toHaveBeenCalled();
            expect(onButton.defaultPrevented).toBe(false);

            toolbarButton.blur();
            press({ code: 'Delete' });
            expect(deleteNodes).toHaveBeenCalledOnce();
        });

        it('adds no node from an editable target or the side panel', () => {
            const addAgent = vi.fn();
            keymap().register('node.agent', addAgent);

            pressOn(attach(document.createElement('input')), { code: 'KeyA', shiftKey: true });
            pressOn(buttonInside('app-node-panel-shell'), { code: 'KeyA', shiftKey: true });
            pressOn(buttonInside('div', 'monaco-editor'), { code: 'KeyA', shiftKey: true });

            expect(addAgent).not.toHaveBeenCalled();
        });

        it('adds one node per press, not one per auto-repeat while the key is held', () => {
            const addAgent = vi.fn();
            keymap().register('node.agent', addAgent);

            press({ code: 'KeyA', shiftKey: true });
            press({ code: 'KeyA', shiftKey: true, repeat: true });

            expect(addAgent).toHaveBeenCalledOnce();
        });
    });

    describe('on mac', () => {
        beforeEach(() => setUp(true));

        it('refuses a physical Ctrl chord because it could never fire on Windows or Linux', () => {
            loadUser();
            const recorded = chordFromEvent(
                new KeyboardEvent('keydown', { code: 'KeyA', ctrlKey: true, shiftKey: true }),
                true
            );

            expect(keymap().addCustom('editing.save', recorded ?? '')).toMatchObject({ rejection: 'mac-ctrl' });
            httpMock.expectNone({ method: 'PATCH' });
        });
    });

    describe('flow actions behind a dialog', () => {
        @Component({ template: '<button type="button">Inside the dialog</button>' })
        class PlainDialogComponent {}

        const ALT_L = { key: 'l', code: 'KeyL', altKey: true };

        afterEach(() => TestBed.inject(Dialog).closeAll());

        it('fires no flow action while a dialog is open, and fires again once it is closed', () => {
            setUp();
            const arrange = vi.fn();
            keymap().register('flow.auto-arrange', arrange);
            const dialogRef = TestBed.inject(Dialog).open(PlainDialogComponent);
            TestBed.tick();

            pressOn(document.querySelector<HTMLButtonElement>('.cdk-dialog-container button')!, ALT_L);
            press(ALT_L);
            expect(arrange).not.toHaveBeenCalled();

            dialogRef.close();
            press(ALT_L);
            expect(arrange).toHaveBeenCalledOnce();
        });
    });
});
