import { ChangeDetectionStrategy, Component, Input, input } from '@angular/core';
import { MatTooltipModule } from '@angular/material/tooltip';
import { RouterModule } from '@angular/router';

import { AppSvgIconComponent } from '../app-svg-icon/app-svg-icon.component';

export type GoToButtonTone = 'flow' | 'accent';

@Component({
    selector: 'app-go-to-button',
    imports: [RouterModule, MatTooltipModule, AppSvgIconComponent],
    templateUrl: './go-to-button.component.html',
    changeDetection: ChangeDetectionStrategy.Eager,
    styleUrl: './go-to-button.component.scss',
})
export class GoToButtonComponent {
    @Input() href: string | null = null;
    @Input() target: '_self' | '_blank' = '_self';
    @Input() variant: 'icon' | 'full' = 'icon';
    @Input() label: string = 'Go to flow';
    @Input() route: string | unknown[] = '/';
    @Input() disabled = false;
    readonly tone = input<GoToButtonTone>('flow');
}
