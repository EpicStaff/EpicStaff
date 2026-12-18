import { ChangeDetectionStrategy, Component, computed, input, output } from '@angular/core';
import { MatTooltipModule } from '@angular/material/tooltip';
import { AppSvgIconComponent, CheckboxComponent, StatusBadgeComponent } from '@shared/components';
import { HasPermissionDirective, TooltipOnOverflowDirective } from '@shared/directives';
import { ActionCode, LlmLibraryModel, ResourceCode } from '@shared/models';

import { ConfigCardMoreMenuComponent } from '../config-card-more-menu/config-card-more-menu.component';

/** "View details" was chosen on a card; `trigger` is the ⋮ button the details dialog should close back to. */
export interface LlmLibraryCardViewDetailsEvent {
    model: LlmLibraryModel;
    trigger: HTMLElement;
}

@Component({
    selector: 'app-llm-library-card',
    imports: [
        MatTooltipModule,
        HasPermissionDirective,
        TooltipOnOverflowDirective,
        AppSvgIconComponent,
        CheckboxComponent,
        ConfigCardMoreMenuComponent,
        StatusBadgeComponent,
    ],
    templateUrl: './llm-library-card.component.html',
    styleUrls: ['./llm-library-card.component.scss'],
    changeDetection: ChangeDetectionStrategy.OnPush,
})
export class LlmLibraryCardComponent {
    public readonly model = input.required<LlmLibraryModel>();
    public readonly selectMode = input(false);
    public readonly selected = input(false);
    /** True while a bulk delete is in flight; disables the selection checkbox and stops
     *  selection from being toggled by a card click. */
    public readonly isDeleting = input(false);
    /** The default roles the config is assigned to, e.g. "Agent LLM"; the card shows a "Default" badge for any. */
    public readonly defaultRoles = input<readonly string[]>([]);

    public readonly editClick = output<LlmLibraryModel>();
    public readonly deleteClick = output<LlmLibraryModel>();
    public readonly selectedChange = output<boolean>();
    public readonly viewDetailsClick = output<LlmLibraryCardViewDetailsEvent>();

    protected readonly reviewTooltip = computed(() => this.model().reviewReasons.join('\n'));
    protected readonly defaultTooltip = computed(() => this.defaultRoles().join('\n'));
    protected readonly hasBottomRow = computed(
        () => this.model().temperature !== null || this.model().needsReview || this.defaultRoles().length > 0
    );

    protected readonly ResourceCode = ResourceCode;
    protected readonly ActionCode = ActionCode;

    protected onCardClick(): void {
        if (!this.selectMode() || this.isDeleting()) return;
        this.selectedChange.emit(!this.selected());
    }

    protected onEdit(): void {
        this.editClick.emit(this.model());
    }

    protected onDelete(): void {
        this.deleteClick.emit(this.model());
    }

    protected onViewDetails(trigger: HTMLElement): void {
        this.viewDetailsClick.emit({ model: this.model(), trigger });
    }
}
