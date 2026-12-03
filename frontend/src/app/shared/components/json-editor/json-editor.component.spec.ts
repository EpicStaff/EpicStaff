import { CUSTOM_ELEMENTS_SCHEMA, signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { FormsModule } from '@angular/forms';
import { MatTooltip } from '@angular/material/tooltip';
import { By } from '@angular/platform-browser';
import { CodeDefaults } from '@shared/models';
import type { editor as MonacoEditor } from 'monaco-editor';
import { MonacoEditorModule } from 'ngx-monaco-editor-v2';

import { ProfileService } from '../../../services/auth/profile.service';
import { ToastService } from '../../../services/notifications';
import { JsonEditorComponent } from './json-editor.component';

describe('JsonEditorComponent header action', () => {
    let fixture: ComponentFixture<JsonEditorComponent>;

    beforeEach(() => {
        TestBed.configureTestingModule({
            imports: [JsonEditorComponent],
            providers: [{ provide: ToastService, useValue: { success: vi.fn() } }],
        });
        // Monaco does not run in jsdom: render its host element as an unknown custom element instead.
        TestBed.overrideComponent(JsonEditorComponent, {
            remove: { imports: [MonacoEditorModule, FormsModule] },
            add: { schemas: [CUSTOM_ELEMENTS_SCHEMA] },
        });
        fixture = TestBed.createComponent(JsonEditorComponent);
        fixture.componentInstance.allowCopy = true;
        fixture.componentInstance.allowExpand = true;
    });

    function headerIcons(): HTMLElement[] {
        return Array.from(fixture.nativeElement.querySelectorAll('.right-section > .action-icon'));
    }

    /** The sprite icon each header action draws, in order. */
    function headerIconNames(): string[] {
        return headerIcons().map((icon) => icon.querySelector('use')!.getAttribute('href')!.replace('#icon-', ''));
    }

    /** The accessible name of each header action, or null when it is not a button. */
    function headerButtonNames(): (string | null)[] {
        return headerIcons().map((icon) =>
            icon instanceof HTMLButtonElement ? icon.getAttribute('aria-label') : null
        );
    }

    /** Every header action is a button; the custom action is the one named after `actionLabel`. */
    function actionButton(): HTMLButtonElement | null {
        return (
            headerIcons().find(
                (icon): icon is HTMLButtonElement =>
                    icon instanceof HTMLButtonElement &&
                    icon.getAttribute('aria-label') === 'Insert example from selected fields'
            ) ?? null
        );
    }

    function actionTooltip(): string {
        const button = actionButton()!;
        return fixture.debugElement
            .queryAll(By.directive(MatTooltip))
            .find((debugElement) => debugElement.nativeElement === button)!
            .injector.get(MatTooltip).message;
    }

    function showAction(): void {
        fixture.componentRef.setInput('actionIcon', 'create-doc');
        fixture.componentRef.setInput('actionLabel', 'Insert example from selected fields');
    }

    it('shows the height drag handle by default and hides it when not resizable', () => {
        fixture.detectChanges();
        expect(fixture.debugElement.query(By.css('.editor-resize-handle'))).not.toBeNull();

        fixture.componentRef.setInput('resizable', false);
        fixture.detectChanges();
        expect(fixture.debugElement.query(By.css('.editor-resize-handle'))).toBeNull();
    });

    it('renders no action by default, only the copy and expand buttons', () => {
        fixture.detectChanges();

        expect(actionButton()).toBeNull();
        expect(headerIconNames()).toEqual(['copy', 'editor-expand']);
        expect(headerButtonNames()).toEqual(['Copy to clipboard', 'Expand editor']);
    });

    it('renders the action as an icon-only button before the copy icon, sized like it', () => {
        showAction();
        fixture.detectChanges();

        expect(headerIconNames()).toEqual(['create-doc', 'copy', 'editor-expand']);
        expect(headerIcons()[0]).toBe(actionButton());
        const button = actionButton()!;
        expect(button.type).toBe('button');
        expect(button.textContent!.trim()).toBe('');
        const actionSvg = button.querySelector('svg')!;
        const copySvg = headerIcons()[1].querySelector('svg')!;
        expect(actionSvg.style.width).toBe('1rem');
        expect(actionSvg.style.width).toBe(copySvg.style.width);
    });

    it('keeps the collapsible toggle first', () => {
        fixture.componentInstance.collapsible = true;
        showAction();
        fixture.detectChanges();

        expect(headerIconNames()).toEqual(['preview', 'create-doc', 'copy', 'editor-expand']);
    });

    it('names the action with its label, as aria-label and tooltip', () => {
        showAction();
        fixture.detectChanges();

        expect(actionButton()!.getAttribute('aria-label')).toBe('Insert example from selected fields');
        expect(actionButton()!.getAttribute('aria-disabled')).toBe('false');
        expect(actionTooltip()).toBe('Insert example from selected fields');
    });

    it('emits action on click', () => {
        const action = vi.fn();
        fixture.componentInstance.action.subscribe(action);
        showAction();
        fixture.detectChanges();

        actionButton()!.click();

        expect(action).toHaveBeenCalledTimes(1);
    });

    it('is aria-disabled but focusable while disabled, shows why, and does not emit', () => {
        const action = vi.fn();
        fixture.componentInstance.action.subscribe(action);
        showAction();
        fixture.componentRef.setInput('actionDisabledReason', 'Select fields first');
        fixture.detectChanges();

        const button = actionButton()!;
        button.click();

        expect(button.getAttribute('aria-disabled')).toBe('true');
        expect(button.disabled).toBe(false);
        expect(button.tabIndex).toBe(0);
        expect(button.getAttribute('aria-label')).toBe('Insert example from selected fields');
        expect(actionTooltip()).toBe('Select fields first');
        expect(action).not.toHaveBeenCalled();
    });

    it('treats empty content as valid only when empty is allowed', () => {
        const validity: boolean[] = [];
        fixture.componentInstance.validationChange.subscribe((valid) => validity.push(valid));
        fixture.componentInstance.onJsonChange('');
        fixture.componentRef.setInput('allowEmpty', true);
        fixture.componentInstance.onJsonChange('  ');
        expect(validity).toEqual([false, true]);
    });
});

describe('JsonEditorComponent example hint', () => {
    const FONT_INFO_OPTION = 50;
    // The signed-in user, with the code editor font size they stored.
    const currentUser = signal<{ id: number; preferences: { code: Partial<CodeDefaults> } }>({
        id: 1,
        preferences: { code: {} },
    });

    /**
     * Stands in for Monaco, which does not run in jsdom: takes a font size as Monaco does, and tells its configuration
     * listeners the font changed.
     */
    class FakeMonacoEditor {
        private fontSize = 12;
        private readonly configurationListeners: ((event: { hasChanged(option: number): boolean }) => void)[] = [];

        updateOptions(options: { fontSize?: number }): void {
            if (options.fontSize === undefined || options.fontSize === this.fontSize) return;
            this.fontSize = options.fontSize;
            for (const listener of this.configurationListeners) {
                listener({ hasChanged: (option) => option === FONT_INFO_OPTION });
            }
        }

        getOption(): { fontFamily: string; fontSize: number } {
            return { fontFamily: 'Fira Code', fontSize: this.fontSize };
        }

        onDidChangeConfiguration(listener: (event: { hasChanged(option: number): boolean }) => void): void {
            this.configurationListeners.push(listener);
        }

        onDidDispose(): { dispose(): void } {
            return { dispose: () => undefined };
        }

        setValue(): void {}

        getAction(): undefined {
            return undefined;
        }
    }

    let fixture: ComponentFixture<JsonEditorComponent>;

    beforeEach(() => {
        vi.stubGlobal('monaco', { editor: { EditorOption: { fontInfo: FONT_INFO_OPTION } } });
        currentUser.set({ id: 1, preferences: { code: { editor_font_size: 14 } } });
        TestBed.configureTestingModule({
            imports: [JsonEditorComponent],
            providers: [
                { provide: ToastService, useValue: { success: vi.fn() } },
                { provide: ProfileService, useValue: { currentUserSignal: currentUser } },
            ],
        });
        TestBed.overrideComponent(JsonEditorComponent, {
            remove: { imports: [MonacoEditorModule, FormsModule] },
            add: { schemas: [CUSTOM_ELEMENTS_SCHEMA] },
        });
        fixture = TestBed.createComponent(JsonEditorComponent);
        fixture.componentInstance.exampleHint = '{ "name": "Ada" }';
        fixture.componentRef.setInput('followsEditorPreferences', true);
        fixture.detectChanges();
        fixture.componentInstance.onEditorInit(new FakeMonacoEditor() as unknown as MonacoEditor.IStandaloneCodeEditor);
        fixture.detectChanges();
    });

    afterEach(() => vi.unstubAllGlobals());

    function hintFontSize(): string {
        return (fixture.nativeElement as HTMLElement).querySelector<HTMLElement>('.example-block__code')!.style
            .fontSize;
    }

    it('draws the example in the font size the editor uses', () => {
        expect(hintFontSize()).toBe('14px');
    });

    it('follows a font size changed while the editor is open', () => {
        currentUser.set({ id: 1, preferences: { code: { editor_font_size: 18 } } });
        TestBed.tick();
        fixture.detectChanges();

        expect(hintFontSize()).toBe('18px');
    });
});
