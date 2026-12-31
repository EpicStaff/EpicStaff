import { Component, input, model } from '@angular/core';
import { SearchComponent } from '@shared/components';

/**
 * The toolbar over the items of a type in the role editor, one for the item list and the file tree: the search, and
 * small notes under it. The owner searches.
 */
@Component({
    selector: 'app-role-items-toolbar',
    imports: [SearchComponent],
    templateUrl: './role-items-toolbar.component.html',
    styleUrls: ['./role-items-toolbar.component.scss'],
})
export class RoleItemsToolbarComponent {
    readonly searchTerm = model('');
    readonly searchPlaceholder = input('Search items...');
    readonly searchAriaLabel = input('Search items');
    /** Small `.status` lines under the toolbar row, in order. */
    readonly notes = input<readonly string[]>([]);
}
