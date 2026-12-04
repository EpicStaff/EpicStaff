import { ChangeDetectionStrategy, Component, inject, input, OnChanges, OnDestroy } from '@angular/core';
import { AbstractControl, FormBuilder, FormGroup } from '@angular/forms';
import { Subscription } from 'rxjs';

import { applyChunkOverlapLimit } from '../../../../helpers/chunk-overlap-limit.util';
import { StrategyModel } from '../../../../models/strategy.model';

@Component({
    changeDetection: ChangeDetectionStrategy.Eager,
    template: '',
})
export abstract class StrategyForm<T extends StrategyModel> implements OnChanges, OnDestroy {
    protected fb = inject(FormBuilder);
    protected strategyForm!: FormGroup;

    parentForm = input.required<FormGroup>();
    params = input.required<T>();
    canUpdate = input<boolean>(true);

    private chunkOverlapLimit: Subscription | null = null;

    // Rebuild form on each document change
    ngOnChanges(): void {
        this.parentForm().removeControl('strategyParams');
        this.strategyForm = this.initializeForm(this.params());
        this.chunkOverlapLimit?.unsubscribe();
        this.chunkOverlapLimit = applyChunkOverlapLimit(this.strategyForm.controls['mainParams']);
        if (this.canUpdate()) {
            this.parentForm().addControl('strategyParams', this.strategyForm);
        }
    }

    ngOnDestroy() {
        this.chunkOverlapLimit?.unsubscribe();
        this.parentForm().removeControl('strategyParams');
    }

    getMainParamControl(control: string): AbstractControl | null | undefined {
        return this.strategyForm.get('mainParams')?.get(control);
    }

    getAdditionalParamControl(control: string): AbstractControl | null | undefined {
        return this.strategyForm.get('additionalParams')?.get(control);
    }

    protected abstract initializeForm(config: T): FormGroup;
}
