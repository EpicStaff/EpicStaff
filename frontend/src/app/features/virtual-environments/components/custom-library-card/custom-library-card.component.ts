import { Component, computed, inject, input, output } from '@angular/core';
import { MatTooltipModule } from '@angular/material/tooltip';
import { AppSvgIconComponent, CheckboxComponent, formatAuthorshipTimestamp } from '@shared/components';
import { TooltipOnOverflowDirective } from '@shared/directives';

import { UserPreferencesService } from '../../../../services/auth/user-preferences.service';
import { CustomLibrary } from '../../models/custom-library.model';
import { ActionsMenuComponent, ActionsMenuItem } from '../actions-menu/actions-menu.component';
import { VenvStatusBadgeComponent } from '../venv-status-badge/venv-status-badge.component';

interface CustomLibraryCardMeta {
    lead: string;
    date: string;
    trail: string;
}

@Component({
    selector: 'app-custom-library-card',
    imports: [
        MatTooltipModule,
        AppSvgIconComponent,
        CheckboxComponent,
        TooltipOnOverflowDirective,
        VenvStatusBadgeComponent,
        ActionsMenuComponent,
    ],
    templateUrl: './custom-library-card.component.html',
    styleUrls: ['./custom-library-card.component.scss'],
})
export class CustomLibraryCardComponent {
    readonly library = input.required<CustomLibrary>();
    readonly canDelete = input<boolean>(false);
    readonly canExport = input<boolean>(false);
    /** Offers Select in the menu: the list has a bulk action for the caller. */
    readonly canSelect = input<boolean>(false);
    /** While the list picks items for a bulk action: the checkbox shows, and a click on the card picks it. */
    readonly selectionMode = input<boolean>(false);
    readonly selected = input<boolean>(false);

    readonly openRequested = output<void>();
    readonly deleteRequested = output<void>();
    readonly exportRequested = output<void>();
    /** The state the star was clicked into, not the one it had. */
    readonly favoriteChange = output<boolean>();
    /** The state the card was clicked into, not the one it had. */
    readonly selectedChange = output<boolean>();

    // Null while a source archive created this library and no build has named it yet.
    protected readonly displayName = computed(() => this.library().name ?? 'Naming pending…');
    protected readonly selectLabel = computed(() => `Select ${this.displayName()}`);
    protected readonly favoriteLabel = computed(() =>
        this.library().is_favorite ? 'Remove from favorites' : 'Add to favorites'
    );
    protected readonly menuItems = computed(() => {
        const items: ActionsMenuItem<'select' | 'export' | 'delete'>[] = [];
        if (this.canSelect() && !this.selected()) items.push({ label: 'Select', value: 'select' });
        if (this.canExport()) items.push({ label: 'Export', value: 'export' });
        if (this.canDelete()) items.push({ label: 'Delete', value: 'delete' });
        return items;
    });

    // Who uploaded the library and when, in the wording the venv card uses.
    protected readonly meta = computed<CustomLibraryCardMeta | null>(() => {
        const library = this.library();
        const owner = library.owner ? library.owner.display_name?.trim() || library.owner.email : '';
        const timestamp = formatAuthorshipTimestamp(library.created_at, this.displayZone());
        if (!owner && !timestamp) return null;
        if (!timestamp) return { lead: owner, date: '', trail: '' };
        return {
            lead: owner ? `${owner} · ` : '',
            date: timestamp.date,
            trail: `, ${timestamp.time}`,
        };
    });

    private readonly displayZone = inject(UserPreferencesService).displayZone;

    /** The whole row opens the library, where its versions are. */
    onCardClick(): void {
        if (this.selectionMode()) {
            this.selectedChange.emit(!this.selected());
            return;
        }
        this.openRequested.emit();
    }

    onToggleFavorite(): void {
        this.favoriteChange.emit(!this.library().is_favorite);
    }

    onMenuAction(action: 'select' | 'export' | 'delete'): void {
        switch (action) {
            case 'select':
                this.selectedChange.emit(true);
                return;
            case 'export':
                this.exportRequested.emit();
                return;
            case 'delete':
                this.deleteRequested.emit();
                return;
        }
    }
}
