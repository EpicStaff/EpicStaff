import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';
import { UserDatePipe } from '@shared/pipes';
import { getRelativeTime } from '@shared/utils';

@Component({
    selector: 'app-updated-at',
    imports: [UserDatePipe],
    templateUrl: './updated-at.component.html',
    styleUrls: ['./updated-at.component.scss'],
    changeDetection: ChangeDetectionStrategy.OnPush,
})
export class UpdatedAtComponent {
    readonly builtAt = input.required<string>();
    readonly nextBuildAt = input<string | null>(null);
    protected readonly builtAgo = computed(() => getRelativeTime(this.builtAt()));
}
