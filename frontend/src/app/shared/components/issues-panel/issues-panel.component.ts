import { NgTemplateOutlet } from '@angular/common';
import { ChangeDetectionStrategy, Component, computed, input, output } from '@angular/core';

import { AppSvgIconComponent } from '../app-svg-icon/app-svg-icon.component';
import { IconButtonComponent } from '../buttons';
import { Issue } from './issues-panel.model';

/**
 * A side panel listing the dialog's blocking errors and non-blocking warnings, each as a card. The whole card is
 * the click target when the issue has a `path`, asking the host to scroll the offending control into view; a
 * right-arrow chevron on the card is a visual affordance only. The panel shrinks to its contents and scrolls
 * internally once the host's `max-height` clips it.
 *
 * It is not a dialog of its own: the host renders it as a sibling inside the same overlay so focus stays in the
 * form, and it does not close when the user interacts with the dialog.
 */
@Component({
    selector: 'app-issues-panel',
    imports: [AppSvgIconComponent, IconButtonComponent, NgTemplateOutlet],
    templateUrl: './issues-panel.component.html',
    styleUrls: ['./issues-panel.component.scss'],
    changeDetection: ChangeDetectionStrategy.OnPush,
    host: {
        '[attr.role]': '"complementary"',
        '[attr.aria-label]': '"Issues"',
    },
})
export class IssuesPanelComponent {
    readonly issues = input.required<Issue[]>();

    readonly scrollTo = output<Issue>();
    readonly closed = output<void>();

    protected readonly count = computed(() => this.issues().length);
    protected readonly headingText = computed(() => {
        const n = this.count();
        return `${n} ${n === 1 ? 'issue' : 'issues'}`;
    });

    protected iconFor(type: Issue['type']): string {
        if (type === 'error') return 'alert-triangle';
        if (type === 'info') return 'exclamation-circle';
        return 'alert-circle';
    }

    protected onScrollTo(issue: Issue): void {
        this.scrollTo.emit(issue);
    }

    protected onClose(): void {
        this.closed.emit();
    }
}
