import { ChangeDetectionStrategy, Component, computed, inject, input, output } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { MatTooltip } from '@angular/material/tooltip';

import { VARIABLE_PREFIX } from '../../../../core/constants/telegram-field-variable-path-prefix';
import { FlowService } from '../../../../services/flow.service';
import { PickerItem } from '../../../input-map/var-picker-flat.component';
import { buildVariablePickerItems, VariablePathPicker } from '../../../input-map/variable-path-picker';

/** The row index this single-input picker always uses; the component holds exactly one row. */
const SINGLE_ROW_INDEX = 0;

@Component({
    selector: 'app-variables-input',
    templateUrl: './variables-input.component.html',
    styleUrls: ['./variables-input.component.scss'],
    imports: [FormsModule, MatTooltip],
    changeDetection: ChangeDetectionStrategy.OnPush,
})
export class VariablesInputComponent {
    readonly required = input<boolean>(false);
    readonly value = input.required<string>();
    readonly updatedValue = output<string>();

    private readonly flowService = inject(FlowService);

    private readonly pickerItems = computed<PickerItem[]>(() => {
        const state = this.flowService.startNodeInitialState();
        if (!state || Object.keys(state).length === 0) return [];
        return buildVariablePickerItems(state);
    });

    /**
     * The raw value shown inline already is the picker's path (it starts with `variables.`), so
     * `pathOf` returns it unchanged and `insert` emits the picker's `fullPath` as the form value.
     */
    protected readonly variablePicker = new VariablePathPicker({
        itemsFor: () => this.pickerItems(),
        insert: (_rowIndex, path) => {
            this.updatedValue.emit(path);
        },
        pathOf: (rawValue: string) => rawValue,
    });

    readonly hasError = computed(() => {
        if (!this.required()) return false;
        return this.value() === VARIABLE_PREFIX;
    });

    onInput(event: Event): void {
        const input = event.target as HTMLInputElement;

        let raw = input.value.slice(VARIABLE_PREFIX.length);
        raw = raw.replace(/\s/g, '');

        this.updatedValue.emit(VARIABLE_PREFIX + raw);
        this.variablePicker.onInput(SINGLE_ROW_INDEX, event);
    }

    onKeyDown(event: KeyboardEvent): void {
        const input = event.target as HTMLInputElement;

        // Block space outright; the picker never acts on it.
        if (event.key === ' ') {
            event.preventDefault();
            return;
        }

        // Guard the `variables.` prefix from deletion; these keys aren't the picker's either.
        if (
            (event.key === 'Backspace' || event.key === 'Delete') &&
            input.selectionStart !== null &&
            input.selectionStart <= VARIABLE_PREFIX.length
        ) {
            event.preventDefault();
            return;
        }

        // Arrow keys, Enter, Escape go to the picker.
        this.variablePicker.onKeydown(SINGLE_ROW_INDEX, event);
    }

    onFocus(event: FocusEvent): void {
        this.variablePicker.onFocus(SINGLE_ROW_INDEX, event);
    }

    onBlur(event: FocusEvent): void {
        this.variablePicker.onBlur(SINGLE_ROW_INDEX, event);
    }
}
