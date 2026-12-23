import { Component, computed, input } from '@angular/core';

import { PluginPreviewListView } from '../../models/plugin-preview-view.model';

/**
 * A titled list of what an action affects, ending with "and N more" when the list was cut short. A list the server
 * counted but sent no names of (the caller's role may not read them) shows the count with `hiddenText`, never as
 * empty. With `emptyText` an empty list says so; `emphasised` makes the section stand out; `hint` adds a note under
 * the list.
 */
@Component({
    selector: 'app-plugin-preview-section',
    templateUrl: './plugin-preview-section.component.html',
    styleUrl: './plugin-preview-section.component.scss',
})
export class PluginPreviewSectionComponent {
    readonly heading = input.required<string>();
    readonly list = input.required<PluginPreviewListView>();
    readonly emptyText = input<string | null>(null);
    readonly emphasised = input(false);
    readonly hint = input<string | null>(null);
    /** Why the names of a counted list are not shown. */
    readonly hiddenText = input('names hidden');

    protected readonly isEmpty = computed(() => this.list().items.length === 0);
    /** Counted, but no name sent: the caller's role may not read them. */
    protected readonly hiddenCount = computed(() => (this.isEmpty() ? this.list().moreCount : 0));
}
