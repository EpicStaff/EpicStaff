import { Component, input, model, output } from '@angular/core';
import { ButtonComponent, HelpTooltipComponent, SearchComponent } from '@shared/components';

/**
 * The toolbar over the items of a type in the role editor, one for the item list and the file tree: the search on
 * the left, "Reset all" with its help on the right, small notes under them. The owner searches and resets.
 */
@Component({
    selector: 'app-role-items-toolbar',
    imports: [ButtonComponent, HelpTooltipComponent, SearchComponent],
    templateUrl: './role-items-toolbar.component.html',
    styleUrls: ['./role-items-toolbar.component.scss'],
})
export class RoleItemsToolbarComponent {
    readonly searchTerm = model('');
    readonly searchPlaceholder = input('Search items...');
    readonly searchAriaLabel = input('Search items');
    /** Hides "Reset all". */
    readonly readonly = input(false);
    readonly resetDisabled = input(false);
    /** What "Reset all" does, behind a "?" next to it; null shows no "?". */
    readonly resetAllHelp = input<string | null>(null);
    /** Small `.status` lines under the toolbar row, in order. */
    readonly notes = input<readonly string[]>([]);
    readonly resetAll = output<void>();
}
