import { ChangeDetectionStrategy, Component, computed, inject } from '@angular/core';
import { FormArray, FormGroup, ReactiveFormsModule, Validators } from '@angular/forms';
import { CustomInputComponent, ValidationErrorsComponent } from '@shared/components';

import { FileExtractorNodeModel } from '../../../core/models/node.model';
import { BaseSidePanel } from '../../../core/models/node-panel.abstract';
import { NODE_PANEL_DIFF } from '../../../core/providers/node-panel-diff.token';
import { mapFieldRowChanges } from '../../../utils/diff';
import { DiffFieldMarkComponent } from '../../diff-field-mark/diff-field-mark.component';
import { InputMapComponent } from '../../input-map/input-map.component';
import { inputMapFromRows } from '../../input-map/input-map-rows';
import { NodeFlowFilesFieldComponent } from '../shared/node-flow-files-field/node-flow-files-field.component';
@Component({
    selector: 'app-file-extractor-node-panel',
    imports: [
        ReactiveFormsModule,
        CustomInputComponent,
        InputMapComponent,
        ValidationErrorsComponent,
        DiffFieldMarkComponent,
        NodeFlowFilesFieldComponent,
    ],
    templateUrl: './file-extractor-node-panel.component.html',
    styleUrls: ['./file-extractor-node-panel.component.scss'],
    changeDetection: ChangeDetectionStrategy.OnPush,
})
export class FileExtractorNodePanelComponent extends BaseSidePanel<FileExtractorNodeModel> {
    /** Changes tab of a version preview: what a restore does to each Input List row; `null` anywhere else. */
    protected readonly inputMapRowChanges = computed(() => mapFieldRowChanges(this.panelDiff(), 'input_map'));

    private readonly panelDiff = inject(NODE_PANEL_DIFF);

    constructor() {
        super();
    }

    public get activeColor(): string {
        return 'var(--accent-color)';
    }

    public get inputMapPairs(): FormArray {
        return this.form.get('input_map') as FormArray;
    }

    protected initializeForm(): FormGroup {
        const form = this.fb.group({
            node_name: [this.node().node_name, this.createNodeNameValidators()],
            input_map: this.fb.array([]),
            output_variable_path: [this.node().output_variable_path || ''],
            graph_storage_file_permissions: [this.node().graphStorageFilePermissions],
        });

        this.initializeInputMap(form);

        return form;
    }

    protected createUpdatedNode(): FileExtractorNodeModel {
        const inputMapValue = inputMapFromRows(this.inputMapPairs.getRawValue());

        return {
            ...this.node(),
            node_name: this.form.value.node_name,
            input_map: inputMapValue,
            output_variable_path: this.form.value.output_variable_path || null,
            graphStorageFilePermissions: this.form.get('graph_storage_file_permissions')!.value ?? undefined,
        };
    }

    private initializeInputMap(form: FormGroup): void {
        const inputMapArray = form.get('input_map') as FormArray;

        if (this.node().input_map && Object.keys(this.node().input_map).length > 0) {
            Object.entries(this.node().input_map).forEach(([key, value]) => {
                inputMapArray.push(
                    this.fb.group({
                        key: [key, Validators.required],
                        value: [value, Validators.required],
                    })
                );
            });
        } else {
            inputMapArray.push(
                this.fb.group({
                    key: [''],
                    value: ['variables.'],
                })
            );
        }
    }
}
