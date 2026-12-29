import { NgTemplateOutlet } from '@angular/common';
import { ChangeDetectionStrategy, Component, computed, input, output } from '@angular/core';
import { AppSvgIconComponent, StatusBadgeComponent, StatusBadgeTone } from '@shared/components';

/** An imported tool's or node's code review state, as a status chip; a toggle when the code has been viewed. */
@Component({
    selector: 'app-review-status-badge',
    imports: [NgTemplateOutlet, AppSvgIconComponent, StatusBadgeComponent],
    templateUrl: './review-status-badge.component.html',
    styleUrls: ['./review-status-badge.component.scss'],
    changeDetection: ChangeDetectionStrategy.OnPush,
})
export class ReviewStatusBadgeComponent {
    public readonly reviewed = input.required<boolean>();
    public readonly reviewedLabel = input<string>('Reviewed');
    public readonly notReviewedLabel = input<string>('Needs review');
    public readonly clickable = input<boolean>(false);
    public readonly toggled = output<void>();

    protected readonly label = computed(() => (this.reviewed() ? this.reviewedLabel() : this.notReviewedLabel()));
    protected readonly tone = computed<StatusBadgeTone>(() => (this.reviewed() ? 'success' : 'orange'));
    protected readonly icon = computed(() => (this.reviewed() ? 'review-checkmark' : 'review-circle'));

    public onToggle(event: Event): void {
        event.stopPropagation();
        this.toggled.emit();
    }
}
