import { A11yModule } from '@angular/cdk/a11y';
import { ChangeDetectionStrategy, Component, computed, EventEmitter, inject, Output } from '@angular/core';
import { AppSvgIconComponent } from '@shared/components';
import { ActionCode } from '@shared/models';

import { FlowReadOnlyService } from '../../../../../../../visual-programming/services/flow-readonly.service';

@Component({
    selector: 'app-save-dropdown',
    imports: [A11yModule, AppSvgIconComponent],
    templateUrl: './save-dropdown.component.html',
    styleUrls: ['./save-dropdown.component.scss'],
    changeDetection: ChangeDetectionStrategy.OnPush,
})
export class SaveDropdownComponent {
    @Output() save = new EventEmitter<void>();
    @Output() saveVersion = new EventEmitter<void>();
    @Output() viewVersionHistory = new EventEmitter<void>();
    @Output() exportFlow = new EventEmitter<void>();

    private readonly flowReadOnly = inject(FlowReadOnlyService);

    protected readonly canExport = computed(() => this.flowReadOnly.canOnOpenFlow(ActionCode.Export));
}
