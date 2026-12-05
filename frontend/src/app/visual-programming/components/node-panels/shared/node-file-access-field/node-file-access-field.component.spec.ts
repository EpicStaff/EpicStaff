import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { Component, signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { FormControl, ReactiveFormsModule } from '@angular/forms';
import { ConfirmationDialogService, MachineFileAccessRow } from '@shared/components';
import { ActionCode, ResourceCode } from '@shared/models';
import { of } from 'rxjs';

import { grantPermissions } from '../../../../utils/testing/permissions.fixture';
import { NodeFileAccessFieldComponent } from './node-file-access-field.component';

const { Read, Update, Delete } = ActionCode;

const REPORT_ROW: MachineFileAccessRow = {
    storage_file: 12,
    can_list: 'unset',
    can_view: 'unset',
    can_edit: 'unset',
    can_delete: 'unset',
};

const HIDDEN_ROW: MachineFileAccessRow = {
    storage_file: null,
    can_list: 'unset',
    can_view: 'allow',
    can_edit: 'unset',
    can_delete: 'unset',
    reference_names: { storage_file: 'salaries.xlsx' },
};

@Component({
    imports: [ReactiveFormsModule, NodeFileAccessFieldComponent],
    template: `<app-node-file-access-field
        [formControl]="control"
        [availableActions]="availableActions()"
        [lockedReason]="lockedReason()"
    />`,
})
class HostComponent {
    readonly control = new FormControl<MachineFileAccessRow[] | undefined>([REPORT_ROW, HIDDEN_ROW]);
    readonly availableActions = signal<('list' | 'view' | 'edit' | 'delete')[]>(['list', 'view', 'edit', 'delete']);
    readonly lockedReason = signal<string | null>(null);
}

describe('NodeFileAccessFieldComponent', () => {
    let fixture: ComponentFixture<HostComponent>;
    let confirm: ReturnType<typeof vi.fn>;

    function render(options: { availableActions?: ('list' | 'view' | 'edit' | 'delete')[] } = {}): HTMLElement {
        confirm = vi.fn(() => of(true));
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfirmationDialogService, useValue: { confirm } },
            ],
        });
        grantPermissions({ [ResourceCode.Files]: [Read] });
        fixture = TestBed.createComponent(HostComponent);
        if (options.availableActions) fixture.componentInstance.availableActions.set(options.availableActions);
        fixture.detectChanges();
        TestBed.inject(HttpTestingController)
            .expectOne((request) => request.url.endsWith('tree/'))
            .flush({
                tree: {
                    children: [
                        {
                            id: 12,
                            name: 'report.csv',
                            path: 'report.csv',
                            type: 'file',
                            entity_actions_allowed: [Read, Update, Delete],
                        },
                    ],
                },
            });
        fixture.detectChanges();
        return fixture.nativeElement as HTMLElement;
    }

    function cell(host: HTMLElement, name: string, column: string): HTMLButtonElement {
        const found = Array.from(host.querySelectorAll<HTMLButtonElement>('.perm-cell')).find((button) =>
            button.getAttribute('aria-label')?.startsWith(`${name}, ${column}:`)
        );
        if (!found) throw new Error(`no ${column} cell for ${name}`);
        return found;
    }

    const columnLabels = (host: HTMLElement): string[] =>
        Array.from(host.querySelectorAll('.file-table__col-perm')).map(
            (column) => column.getAttribute('aria-label')?.split(' ')[0] ?? ''
        );

    it('shows the rows of the node, the hidden one by its name', () => {
        const host = render();

        expect(host.textContent).toContain('report.csv');
        expect(host.textContent).toContain('salaries.xlsx');
    });

    it('puts a toggled cell on the node, keeping the hidden row as it is', () => {
        const host = render();

        cell(host, 'report.csv', 'Edit').click();

        expect(fixture.componentInstance.control.value).toEqual([{ ...REPORT_ROW, can_edit: 'allow' }, HIDDEN_ROW]);
    });

    it('offers only View on a node that may only view files', () => {
        const host = render({ availableActions: ['view'] });

        expect(columnLabels(host)).toEqual(['View']);
    });

    it('"Remove all files" keeps the row of a file the user cannot see, after confirming', () => {
        const host = render();

        host.querySelector<HTMLButtonElement>('[aria-label="Remove all files"]')!.click();

        expect(confirm).toHaveBeenCalledOnce();
        expect(fixture.componentInstance.control.value).toEqual([HIDDEN_ROW]);
    });

    it('shows a node of an old version without a list as an empty list', () => {
        confirm = vi.fn();
        TestBed.configureTestingModule({
            providers: [provideHttpClient(), provideHttpClientTesting()],
        });
        grantPermissions({ [ResourceCode.Files]: [] });
        fixture = TestBed.createComponent(HostComponent);
        fixture.componentInstance.control.setValue(undefined);
        fixture.detectChanges();

        // Without Files:Read the tree is not asked for.
        TestBed.inject(HttpTestingController).expectNone((request) => request.url.endsWith('tree/'));
        expect((fixture.nativeElement as HTMLElement).querySelectorAll('.file-row')).toHaveLength(0);
    });
});
