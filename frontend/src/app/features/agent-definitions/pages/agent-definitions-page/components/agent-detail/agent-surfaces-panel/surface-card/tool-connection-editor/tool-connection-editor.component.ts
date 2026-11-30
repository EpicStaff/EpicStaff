import { Component, computed, DestroyRef, effect, inject, input, output, signal, untracked } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { FormControl, ReactiveFormsModule } from '@angular/forms';
import { MatTooltip } from '@angular/material/tooltip';
import { AppSvgIconComponent, CustomInputComponent, SchemaFieldComponent } from '@shared/components';
import { JsonSchemaProperty, JsonSchemaType, SchemaWidget } from '@shared/models';
import { deepEqual } from '@shared/utils';
import { debounceTime } from 'rxjs/operators';

import { SurfacePythonTool } from '../../../../../../../models/surface.model';
import {
    missingConnectionSettings,
    SurfaceToolOption,
    ToolSettingVariable,
} from '../../../../../../../models/surface-card.model';

/** How long a settings edit waits for the next keystroke before it is emitted (and autosaved). */
const SETTINGS_EMIT_DEBOUNCE_MS = 500;
/** A setting holding exactly one secret reference is edited with the secret picker. */
const WHOLE_SECRET_MARKER = /^epicstaff_secret\(\s*[^)\s][^)]*\)$/;

interface SettingRow {
    variable: ToolSettingVariable;
    control: FormControl<unknown>;
    property: JsonSchemaProperty;
    /** A text setting can switch between a typed value and a secret reference. */
    canBeSecret: boolean;
}

/**
 * Edits one connection of a python tool to a surface: the name and description the agent sees, and the values of
 * the tool's user-set variables. A text setting is either typed in or picked as an organization secret; a secret is
 * stored as its `epicstaff_secret(<name>)` reference, never its value.
 */
@Component({
    selector: 'app-tool-connection-editor',
    imports: [AppSvgIconComponent, CustomInputComponent, MatTooltip, ReactiveFormsModule, SchemaFieldComponent],
    templateUrl: './tool-connection-editor.component.html',
    styleUrl: './tool-connection-editor.component.scss',
})
export class ToolConnectionEditorComponent {
    readonly tool = input.required<SurfaceToolOption>();
    readonly connection = input.required<SurfacePythonTool>();
    readonly readOnly = input(false);
    /** Another connection of the same tool is left, so this one may go. */
    readonly removable = input(false);
    readonly connectionChange = output<SurfacePythonTool>();
    readonly remove = output<void>();

    /** The text settings edited as a secret reference rather than a typed value. */
    protected readonly secretSettings = signal<ReadonlySet<string>>(new Set());
    protected readonly missingSettings = computed(
        () => new Set(missingConnectionSettings(this.tool().settingVariables ?? [], this.connection().settings))
    );
    protected readonly settingRows = computed<SettingRow[]>(() => {
        const secretSettings = this.secretSettings();
        return (this.tool().settingVariables ?? []).map((variable) => {
            const canBeSecret = isTextType(variable.type);
            const widget: SchemaWidget = canBeSecret
                ? secretSettings.has(variable.name)
                    ? 'secret'
                    : 'text'
                : widgetFor(variable.type);
            return {
                variable,
                control: this.controlFor(variable.name),
                canBeSecret,
                property: {
                    type: [jsonTypeFor(variable.type), 'null'],
                    title:
                        variable.inputType === 'mixed' ? `${variable.name} (the agent may override it)` : variable.name,
                    description: variable.description,
                    'x-widget': widget,
                },
            };
        });
    });

    protected readonly nameControl = new FormControl('', { nonNullable: true, updateOn: 'blur' });
    protected readonly descriptionControl = new FormControl('', { nonNullable: true, updateOn: 'blur' });

    private readonly destroyRef = inject(DestroyRef);
    private readonly settingControls = new Map<string, FormControl<unknown>>();
    /**
     * The value each field last showed or sent, by field ("name", "description" or "settings.<variable>"). A
     * connection that comes back holding it brings nothing new for that field, so the field keeps what the user typed
     * since, instead of being reset to the older value the server echoes.
     */
    private readonly knownValues = new Map<string, unknown>();

    constructor() {
        effect(() => {
            const connection = this.connection();
            const readOnly = this.readOnly();
            untracked(() => this.showConnection(connection, readOnly));
        });

        this.nameControl.valueChanges.pipe(takeUntilDestroyed()).subscribe((name) => this.emit({ name: name.trim() }));
        this.descriptionControl.valueChanges
            .pipe(takeUntilDestroyed())
            .subscribe((description) => this.emit({ description: description.trim() }));
    }

    protected toggleSecret(name: string): void {
        if (this.readOnly()) return;
        this.secretSettings.update((current) => {
            const next = new Set(current);
            if (!next.delete(name)) next.add(name);
            return next;
        });
        // A typed value is no secret reference and the other way round, so switching clears the setting.
        this.controlFor(name).setValue(null);
    }

    private showConnection(connection: SurfacePythonTool, readOnly: boolean): void {
        this.show('name', this.nameControl, connection.name ?? '');
        this.show('description', this.descriptionControl, connection.description ?? '');
        const settings = connection.settings ?? {};
        const secretSettings = new Set(this.secretSettings());
        for (const variable of this.tool().settingVariables ?? []) {
            const value = settings[variable.name] ?? null;
            // A value tells which control edits it; an empty setting keeps the control the user picked, or switching
            // to the secret picker (which empties the setting) would switch straight back once the edit comes back.
            if (typeof value === 'string' && WHOLE_SECRET_MARKER.test(value)) secretSettings.add(variable.name);
            else if (value !== null && value !== '') secretSettings.delete(variable.name);
            this.show(`settings.${variable.name}`, this.controlFor(variable.name), value);
        }
        this.secretSettings.set(secretSettings);
        for (const control of [this.nameControl, this.descriptionControl, ...this.settingControls.values()]) {
            if (readOnly) control.disable({ emitEvent: false });
            else control.enable({ emitEvent: false });
        }
    }

    private show(field: string, control: FormControl<unknown> | FormControl<string>, value: unknown): void {
        if (this.knownValues.has(field) && deepEqual(this.knownValues.get(field), value)) return;
        this.knownValues.set(field, value);
        (control as FormControl<unknown>).setValue(value, { emitEvent: false });
    }

    private controlFor(name: string): FormControl<unknown> {
        let control = this.settingControls.get(name);
        if (!control) {
            control = new FormControl<unknown>(null);
            control.valueChanges
                .pipe(debounceTime(SETTINGS_EMIT_DEBOUNCE_MS), takeUntilDestroyed(this.destroyRef))
                .subscribe(() => this.emit({ settings: this.currentSettings() }));
            this.settingControls.set(name, control);
        }
        return control;
    }

    /** What the setting controls hold; a setting left empty is not sent, so the tool's default applies. */
    private currentSettings(): Record<string, unknown> {
        const settings: Record<string, unknown> = {};
        for (const variable of this.tool().settingVariables ?? []) {
            const value = this.controlFor(variable.name).value;
            if (value !== null && value !== undefined && value !== '') settings[variable.name] = value;
        }
        return settings;
    }

    private emit(change: Partial<SurfacePythonTool>): void {
        if (this.readOnly()) return;
        if (change.name !== undefined) this.knownValues.set('name', change.name);
        if (change.description !== undefined) this.knownValues.set('description', change.description);
        if (change.settings !== undefined) {
            for (const variable of this.tool().settingVariables ?? []) {
                this.knownValues.set(`settings.${variable.name}`, change.settings[variable.name] ?? null);
            }
        }
        this.connectionChange.emit({ ...this.connection(), ...change });
    }
}

function isTextType(type: string): boolean {
    return type === 'string' || type === 'any';
}

function widgetFor(type: string): SchemaWidget {
    if (type === 'integer' || type === 'number') return 'stepper';
    if (type === 'boolean') return 'toggle';
    return 'json';
}

function jsonTypeFor(type: string): JsonSchemaType {
    if (type === 'integer' || type === 'number' || type === 'boolean' || type === 'array' || type === 'object') {
        return type;
    }
    // Older tools name the structured types `list` and `obj`.
    if (type === 'list') return 'array';
    if (type === 'obj') return 'object';
    return 'string';
}
