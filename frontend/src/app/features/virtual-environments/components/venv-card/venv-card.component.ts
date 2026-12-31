import { ConnectedPosition, OverlayModule } from '@angular/cdk/overlay';
import { Component, computed, ElementRef, inject, input, output, signal, viewChild } from '@angular/core';
import { MatTooltipModule } from '@angular/material/tooltip';
import {
    AppSvgIconComponent,
    CheckboxComponent,
    formatAuthorshipTimestamp,
    StatusBadgeComponent,
} from '@shared/components';
import {
    OverflowBadgeDirective,
    OverflowItemDirective,
    OverflowItemsDirective,
    TooltipOnOverflowDirective,
} from '@shared/directives';

import { UserPreferencesService } from '../../../../services/auth/user-preferences.service';
import { BUILDING_STATUSES, Venv, VenvLib, VenvLibUpdate } from '../../models/venv.model';
import { ActionsMenuComponent, ActionsMenuItem } from '../actions-menu/actions-menu.component';
import { VenvStatusBadgeComponent } from '../venv-status-badge/venv-status-badge.component';

// The hover hint lists this many updates at most, so a venv with many of them keeps a readable hint.
const MAX_HINT_UPDATES = 10;

type VenvCardMenuAction = 'select' | 'set-default' | 'remove-default' | 'export' | 'delete';

interface VenvCardMeta {
    lead: string;
    date: string;
    trail: string;
}

@Component({
    selector: 'app-venv-card',
    imports: [
        OverlayModule,
        MatTooltipModule,
        AppSvgIconComponent,
        CheckboxComponent,
        OverflowItemsDirective,
        OverflowItemDirective,
        OverflowBadgeDirective,
        TooltipOnOverflowDirective,
        VenvStatusBadgeComponent,
        StatusBadgeComponent,
        ActionsMenuComponent,
    ],
    templateUrl: './venv-card.component.html',
    styleUrls: ['./venv-card.component.scss'],
})
export class VenvCardComponent {
    readonly venv = input.required<Venv>();
    readonly canEdit = input<boolean>(false);
    readonly canDelete = input<boolean>(false);
    readonly canExport = input<boolean>(false);
    /** Offers Select in the menu: the list has a bulk action for the caller. */
    readonly canSelect = input<boolean>(false);
    /** While the list picks items for a bulk action: the checkbox shows, and a click on the card picks it. */
    readonly selectionMode = input<boolean>(false);
    readonly selected = input<boolean>(false);

    readonly editRequested = output<void>();
    readonly deleteRequested = output<void>();
    readonly exportRequested = output<void>();
    /** The state the star was clicked into, not the one it had. */
    readonly favoriteChange = output<boolean>();
    /** The default mark the menu asked for: true for Set as default, false for Remove default. */
    readonly defaultChange = output<boolean>();
    /** The state the card was clicked into, not the one it had. */
    readonly selectedChange = output<boolean>();
    /** The names of the libraries to update to the version the update check found for them. */
    readonly updateRequested = output<ReadonlySet<string>>();

    private readonly nameButton = viewChild<ElementRef<HTMLButtonElement>>('nameButton');
    private readonly favoriteButton = viewChild.required<ElementRef<HTMLButtonElement>>('favoriteButton');

    protected readonly hiddenLibsOpen = signal(false);
    protected readonly updatesOpen = signal(false);

    protected readonly selectLabel = computed(() => `Select ${this.venv().name}`);
    protected readonly menuItems = computed(() => {
        const items: ActionsMenuItem<VenvCardMenuAction>[] = [];
        if (this.canSelect() && !this.selected()) items.push({ label: 'Select', value: 'select' });
        // Making a venv the default needs the permission that editing it does.
        if (this.canEdit()) {
            if (this.venv().is_default) {
                items.push({ label: 'Remove default', value: 'remove-default' });
            } else if (this.venv().status !== 'failed') {
                // A failed build gives code nothing to run in, so it cannot be the default.
                items.push({ label: 'Set as default', value: 'set-default' });
            }
        }
        if (this.canExport()) items.push({ label: 'Export', value: 'export' });
        if (this.canDelete()) items.push({ label: 'Delete', value: 'delete' });
        return items;
    });
    protected readonly favoriteLabel = computed(() =>
        this.venv().is_favorite ? 'Remove from favorites' : 'Add to favorites'
    );

    protected readonly updates = computed<VenvLibUpdate[]>(() =>
        this.venv().libs.flatMap((lib) =>
            lib.available_version
                ? [{ name: lib.name, installedVersion: lib.version ?? '', availableVersion: lib.available_version }]
                : []
        )
    );
    protected readonly hintUpdates = computed(() => this.updates().slice(0, MAX_HINT_UPDATES));
    protected readonly hiddenUpdatesCount = computed(() => this.updates().length - this.hintUpdates().length);
    protected readonly updatesHeader = computed(() => {
        const count = this.updates().length;
        return count === 1 ? '1 update available:' : `${count} updates available:`;
    });
    protected readonly updatableLibNames = computed(() => new Set(this.updates().map((update) => update.name)));
    // An update is a change of the libraries: it needs the same rights, and a venv still building finishes first.
    protected readonly canUpdateLibraries = computed(
        () => this.canEdit() && !this.venv().libs_lock && !BUILDING_STATUSES.has(this.venv().status)
    );
    // What a click on the arrow does, or why it does nothing; nothing to say to a viewer who may not edit.
    protected readonly updatesHint = computed(() => {
        if (!this.canEdit()) return null;
        if (this.venv().libs_lock) return 'The libraries are locked, so they cannot be updated.';
        if (BUILDING_STATUSES.has(this.venv().status)) return 'Wait for the build to finish to update.';
        return this.updates().length === 1 ? 'Click to update it.' : 'Click to update them all.';
    });

    protected readonly meta = computed<VenvCardMeta | null>(() => {
        const venv = this.venv();
        const owner = venv.owner ? venv.owner.display_name?.trim() || venv.owner.email : '';
        const timestamp = formatAuthorshipTimestamp(venv.created_at, this.displayZone());
        if (!owner && !timestamp) return null;
        if (!timestamp) return { lead: owner, date: '', trail: '' };
        return {
            lead: owner ? `${owner} · ` : '',
            date: timestamp.date,
            trail: `, ${timestamp.time}`,
        };
    });

    protected readonly updatesPositions: ConnectedPosition[] = [
        { originX: 'end', originY: 'top', overlayX: 'end', overlayY: 'bottom', offsetY: -8 },
        { originX: 'end', originY: 'bottom', overlayX: 'end', overlayY: 'top', offsetY: 8 },
    ];
    protected readonly hiddenLibsPositions: ConnectedPosition[] = [
        { originX: 'start', originY: 'top', overlayX: 'start', overlayY: 'bottom', offsetY: -8 },
        { originX: 'start', originY: 'bottom', overlayX: 'start', overlayY: 'top', offsetY: 8 },
    ];

    private readonly displayZone = inject(UserPreferencesService).displayZone;

    /** Focuses the name button, which opens the venv; the star where the venv cannot be edited. */
    focus(): void {
        (this.nameButton() ?? this.favoriteButton()).nativeElement.focus();
    }

    // appOverflowItems hides chips from the end, so the hidden ones are the last `count`.
    hiddenLibs(count: number): VenvLib[] {
        return count > 0 ? this.venv().libs.slice(-count) : [];
    }

    /** The whole card opens the venv, so the row carries the action the pencil used to. */
    onCardClick(): void {
        if (this.selectionMode()) {
            this.selectedChange.emit(!this.selected());
            return;
        }
        if (!this.canEdit()) return;
        this.editRequested.emit();
    }

    requestUpdateAll(): void {
        if (!this.canUpdateLibraries()) return;
        this.updatesOpen.set(false);
        this.updateRequested.emit(this.updatableLibNames());
    }

    onToggleFavorite(): void {
        this.favoriteChange.emit(!this.venv().is_favorite);
    }

    onMenuAction(action: VenvCardMenuAction): void {
        switch (action) {
            case 'set-default':
                this.defaultChange.emit(true);
                return;
            case 'remove-default':
                this.defaultChange.emit(false);
                return;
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
