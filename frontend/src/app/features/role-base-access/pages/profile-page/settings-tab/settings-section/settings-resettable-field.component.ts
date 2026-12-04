import { Component, input, output } from '@angular/core';
import { MatTooltipModule } from '@angular/material/tooltip';
import { AppSvgIconComponent } from '@shared/components';
import { generateUuid } from '@shared/utils';

/**
 * A preference's field (projected) with the button that brings its default back beside it. While the default applies,
 * the button is hidden, and a visually hidden "Default" note is there for the field to point its `aria-describedby`
 * at (`defaultNoteId`), so a screen reader says the value is the default. The section decides what a reset does and
 * where the focus goes after it.
 */
@Component({
    selector: 'app-settings-resettable-field',
    templateUrl: './settings-resettable-field.component.html',
    styleUrls: ['./settings-resettable-field.component.scss'],
    imports: [AppSvgIconComponent, MatTooltipModule],
})
export class SettingsResettableFieldComponent {
    /** The preference's name, for the reset button's accessible name. */
    readonly label = input.required<string>();
    readonly followsDefault = input.required<boolean>();

    readonly reset = output<void>();

    readonly defaultNoteId = `settings-default-note-${generateUuid()}`;
}
