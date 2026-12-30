import { Component, computed, ElementRef, input, viewChild } from '@angular/core';
import { FormControl, ReactiveFormsModule } from '@angular/forms';
import { ALLOWED_SOURCE_ENTRIES_MAX } from '@shared/models';
import {
    allowedSenderEntryError,
    AllowedSenderEntryRules,
    isRepeatedSenderEntry,
    REPEATED_SENDER_ENTRY_NOTE,
    senderEntryKey,
} from '@shared/utils';

import { RadioButtonComponent } from '../radio-button/radio-button.component';
import { StringListComponent } from '../string-list/string-list.component';
import { TooltipComponent } from '../tooltip/tooltip.component';

/** `any`: every address may call. `list`: only the listed addresses and ranges. */
export type AllowedSendersMode = 'any' | 'list';

/** The line under the choice while it is picked: what each one means for a caller. */
export type AllowedSendersHints = Readonly<Record<AllowedSendersMode, string>>;

interface AllowedSendersModeOption {
    value: AllowedSendersMode;
    label: string;
}

const LIST_OPTION_LABEL = 'Only these addresses';

let nextFieldId = 0;

/**
 * Who may call something reached over the network (a webhook trigger, a desk's bot API): any address, or only the
 * listed IPv4 / IPv6 addresses and ranges. The parent owns both controls and the error said under the setting; this
 * field draws them with their hints, entry checks and screen-reader wiring, or lists them as text when read-only.
 * Content marked `stringListExtraRows` or `stringListExtraActions` goes into the list's frame (a preset row, its add
 * button), styled by the parent that declares it.
 */
@Component({
    selector: 'app-allowed-senders-field',
    imports: [ReactiveFormsModule, RadioButtonComponent, StringListComponent, TooltipComponent],
    templateUrl: './allowed-senders-field.component.html',
    styleUrls: ['./allowed-senders-field.component.scss'],
})
export class AllowedSendersFieldComponent {
    readonly modeControl = input.required<FormControl<AllowedSendersMode | null>>();
    /** The typed entries; in use only while the mode is `list`. */
    readonly listControl = input.required<FormControl<string[] | null>>();
    /**
     * The controls' current values, as the parent follows them: a control's value is not a signal, and a parent may
     * set it without an event (loading a stored setting).
     */
    readonly mode = input.required<AllowedSendersMode>();
    readonly entries = input.required<readonly string[]>();
    /** The Any choice's name and which entries are refused here. */
    readonly rules = input.required<AllowedSenderEntryRules>();
    readonly hints = input.required<AllowedSendersHints>();
    readonly tooltipText = input.required<string>();
    /** The distinct entries the list may hold, repeats counted once. */
    readonly maxEntries = input<number>(ALLOWED_SOURCE_ENTRIES_MAX);
    readonly maxEntriesText = input.required<string>();
    /** Why the setting cannot be saved as it is (an empty list, a refusal), said under it; null when it can. */
    readonly error = input<string | null>(null);
    /** Lists the setting as text: the Any choice's name, or the entries. */
    readonly readonly = input<boolean>(false);
    /** Shown after the typed entries when read-only: what the parent's own rows of the list stand for. */
    readonly readonlyExtraEntries = input<readonly string[]>([]);

    private readonly list = viewChild(StringListComponent);
    private readonly listHost = viewChild<StringListComponent, ElementRef<HTMLElement>>(StringListComponent, {
        read: ElementRef,
    });

    protected readonly modeOptions = computed((): AllowedSendersModeOption[] => [
        { value: 'any', label: this.rules().anyOptionLabel },
        { value: 'list', label: LIST_OPTION_LABEL },
    ]);
    protected readonly hint = computed(() => this.hints()[this.mode()]);
    protected readonly describedBy = computed(() =>
        this.error() ? `${this.textIds.hint} ${this.textIds.error}` : this.textIds.hint
    );
    protected readonly readonlyEntries = computed((): readonly string[] =>
        this.mode() === 'list' ? [...this.entries(), ...this.readonlyExtraEntries()] : [this.rules().anyOptionLabel]
    );
    protected readonly entryError = computed(() => {
        const rules = this.rules();
        return (entry: string): string | null => allowedSenderEntryError(entry, rules);
    });

    protected readonly textIds = senderTextIds(nextFieldId++);
    protected readonly entryKey = senderEntryKey;
    /** A repeat is only remarked on: the server keeps one of the same entries, so it never blocks a save. */
    protected readonly entryNote = (entry: string, entriesAbove: readonly string[]): string | null =>
        isRepeatedSenderEntry(entry, entriesAbove) ? REPEATED_SENDER_ENTRY_NOTE : null;

    /** The list's element, to scroll to and focus; null while the mode is not `list` or the field is read-only. */
    listElement(): HTMLElement | null {
        return this.listHost()?.nativeElement ?? null;
    }

    /** Puts the focus on the list's add button, or on its last row while the button is disabled at the cap. */
    focusAddButtonOrLastRow(): void {
        this.list()?.focusAddButtonOrLastRow();
    }
}

/** Unique per field: the ids of the hint and the error the group points at. */
function senderTextIds(fieldId: number): { hint: string; error: string } {
    const prefix = `allowed-senders-${fieldId}`;
    return { hint: `${prefix}-hint`, error: `${prefix}-error` };
}
