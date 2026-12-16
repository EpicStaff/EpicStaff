import { ChangeDetectionStrategy, Component, input, output } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { MatTooltip } from '@angular/material/tooltip';
import { AppSvgIconComponent } from '@shared/components';

@Component({
    selector: 'app-tree-search',
    imports: [FormsModule, MatTooltip, AppSvgIconComponent],
    templateUrl: './tree-search.component.html',
    styleUrls: ['./tree-search.component.scss'],
    changeDetection: ChangeDetectionStrategy.OnPush,
})
export class TreeSearchComponent {
    value = input('');
    /** What the box searches: its accessible name and, with dots after it, the placeholder. */
    readonly label = input('Search surfaces, agents, tools');
    valueChange = output<string>();

    onInput(v: string): void {
        this.valueChange.emit(v);
    }

    onClear(): void {
        this.valueChange.emit('');
    }
}
