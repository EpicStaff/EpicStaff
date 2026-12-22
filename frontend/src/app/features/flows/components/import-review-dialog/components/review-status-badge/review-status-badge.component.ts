import { NgClass } from '@angular/common';
import { ChangeDetectionStrategy, Component, computed, input, output } from '@angular/core';
import { AppSvgIconComponent } from '@shared/components';

@Component({
    selector: 'app-review-status-badge',
    imports: [NgClass, AppSvgIconComponent],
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

    public onToggle(event: Event): void {
        event.stopPropagation();
        this.toggled.emit();
    }
}
