import { ChangeDetectionStrategy, Component, computed, inject } from '@angular/core';
import { FormArray, FormGroup, ReactiveFormsModule, Validators } from '@angular/forms';
import { CustomInputComponent, ValidationErrorsComponent } from '@shared/components';

import { AudioToTextNodeModel } from '../../../core/models/node.model';
import { BaseSidePanel } from '../../../core/models/node-panel.abstract';
import { NODE_PANEL_DIFF } from '../../../core/providers/node-panel-diff.token';
import { mapFieldRowChanges } from '../../../utils/diff';
import { DiffFieldMarkComponent } from '../../diff-field-mark/diff-field-mark.component';
import { InputMapComponent } from '../../input-map/input-map.component';
import { inputMapFromRows } from '../../input-map/input-map-rows';
import { NodeFileAccessFieldComponent } from '../shared/node-file-access-field/node-file-access-field.component';
@Component({
    selector: 'app-audio-to-text-node-panel',
    imports: [
        ReactiveFormsModule,
        CustomInputComponent,
        InputMapComponent,
        ValidationErrorsComponent,
        DiffFieldMarkComponent,
        NodeFileAccessFieldComponent,
    ],
    template: `
        <div class="panel-container">
            <div class="panel-content">
                <form
                    [formGroup]="form"
                    class="form-container"
                >
                    <!-- Node Name Field -->
                    <div class="node-name-field">
                        <app-diff-field-mark [diffField]="'node_name'">
                            <app-custom-input
                                label="Node Name"
                                tooltipText="A label for this node. Names may repeat — the #N under the name identifies the node."
                                formControlName="node_name"
                                placeholder="Enter node name"
                                [activeColor]="activeColor"
                                [readonly]="isReadOnly()"
                            ></app-custom-input>
                        </app-diff-field-mark>
                        <app-validation-errors [control]="form.get('node_name')!" />
                    </div>

                    <!-- Input Map Key-Value Pairs -->
                    <div class="input-map">
                        <app-input-map
                            [activeColor]="activeColor"
                            [readonly]="isReadOnly()"
                            [rowChanges]="inputMapRowChanges()"
                        ></app-input-map>
                    </div>

                    <!-- Output Variable Path -->
                    <app-diff-field-mark [diffField]="'output_variable_path'">
                        <app-custom-input
                            label="Output Variable Path"
                            tooltipText="The path where the output of this node will be stored in your flow variables. Leave empty if you don't need to store the output."
                            formControlName="output_variable_path"
                            placeholder="Enter output variable path (leave empty for null)"
                            [activeColor]="activeColor"
                            [readonly]="isReadOnly()"
                        ></app-custom-input>
                    </app-diff-field-mark>

                    <app-diff-field-mark
                        [diffField]="'storage_access_list'"
                        [diffGroup]="true"
                    >
                        <app-node-file-access-field
                            formControlName="storage_access_list"
                            [availableActions]="viewOnly"
                            [readonly]="isReadOnly()"
                            [lockedReason]="fileAccessLockedReason()"
                            [refusal]="fileAccessRefusal()"
                        />
                    </app-diff-field-mark>
                </form>
            </div>
        </div>
    `,
    styles: [
        `
            @use '../../../styles/node-panel-mixins.scss' as mixins;

            .panel-container {
                display: flex;
                flex-direction: column;
                height: 100%;
                min-height: 0;
            }

            .panel-content {
                @include mixins.panel-content;
            }

            .section-header {
                @include mixins.section-header;
            }

            .form-container {
                @include mixins.form-container;
            }

            // Isolated from the parent's gap so the input-to-error spacing is independent.
            .node-name-field {
                display: flex;
                flex-direction: column;
            }

            // !important: same specificity as the component's own default margin.
            ::ng-deep .node-name-field .validation-errors {
                margin: 4px 0 0 !important;
            }

            .btn-primary {
                @include mixins.primary-button;
            }

            .btn-secondary {
                @include mixins.secondary-button;
            }
        `,
    ],
    changeDetection: ChangeDetectionStrategy.OnPush,
})
export class AudioToTextNodePanelComponent extends BaseSidePanel<AudioToTextNodeModel> {
    /** Changes tab of a version preview: what a restore does to each Input List row; `null` anywhere else. */
    protected readonly inputMapRowChanges = computed(() => mapFieldRowChanges(this.panelDiff(), 'input_map'));

    /** The node only reads files: its list offers View alone. */
    protected readonly viewOnly = ['view'] as const;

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
            storage_access_list: [this.node().storageAccessList],
        });

        this.initializeInputMap(form);

        return form;
    }

    protected createUpdatedNode(): AudioToTextNodeModel {
        const inputMapValue = inputMapFromRows(this.inputMapPairs.getRawValue());

        return {
            ...this.node(),
            node_name: this.form.value.node_name,
            input_map: inputMapValue,
            output_variable_path: this.form.value.output_variable_path || null,
            storageAccessList: this.form.get('storage_access_list')?.value ?? undefined,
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
