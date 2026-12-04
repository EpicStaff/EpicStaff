import { NgTemplateOutlet } from '@angular/common';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import {
    Component,
    CUSTOM_ELEMENTS_SCHEMA,
    EnvironmentProviders,
    NO_ERRORS_SCHEMA,
    Provider,
    signal,
} from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { FormArray, FormBuilder, FormGroup, ReactiveFormsModule } from '@angular/forms';
import { MatTooltip } from '@angular/material/tooltip';
import { By } from '@angular/platform-browser';

import { GraphSessionService } from '../../../features/flows/services/flows-sessions.service';
import { RunSessionSSEService } from '../../../pages/running-graph/services/graph-session-sse.service';
import { ConfigService } from '../../../services/config';
import { FlowService } from '../../services/flow.service';
import { PythonCodeRunService } from '../../services/python-code-run.service';
import { SidePanelService } from '../../services/side-panel.service';
import { MapKeyChange } from '../../utils/diff';
import { DiffFieldMarkComponent } from '../diff-field-mark/diff-field-mark.component';
import { provideChangesTabDiff } from '../missing-reference-note/missing-reference-note.testing';
import { InputMapComponent } from './input-map.component';

const SHARED_PROVIDERS = [
    { provide: FlowService, useValue: { startNodeInitialState: signal({}) } },
    { provide: PythonCodeRunService, useValue: {} },
    { provide: RunSessionSSEService, useValue: { status: signal(null) } },
    { provide: SidePanelService, useValue: { triggerAutosave: () => undefined } },
];

/** Renders the component's rows and buttons only; its tooltips and child components are not needed here. */
function configure(providers: (Provider | EnvironmentProviders)[]): void {
    TestBed.configureTestingModule({ providers: [...SHARED_PROVIDERS, ...providers] });
    TestBed.overrideComponent(InputMapComponent, {
        set: { imports: [ReactiveFormsModule], schemas: [NO_ERRORS_SCHEMA] },
    });
}

const inputListOf = (rows: [key: string, value: string][]): FormArray =>
    new FormArray(rows.map(([key, value]) => new FormBuilder().group({ key: [key], value: [value] })));

// The Python node panel's side of the variable picker: the form that holds the Input List.
@Component({
    imports: [ReactiveFormsModule, InputMapComponent],
    template: `<form [formGroup]="form"><app-input-map /></form>`,
})
class PythonPanelHostComponent {
    readonly form: FormGroup = new FormBuilder().group({
        input_map: inputListOf([['user', 'variables.']]),
        test_input: new FormArray([]),
    });
}

describe('InputMapComponent variable picker', () => {
    it('puts the first variable under the typed object into the row on Enter', () => {
        configure([
            { provide: GraphSessionService, useValue: {} },
            {
                provide: FlowService,
                useValue: {
                    startNodeInitialState: signal({
                        variables: { my_object: { user_id: 'u-1', user_email: 'test@mail.com' } },
                    }),
                },
            },
        ]);
        const fixture = TestBed.createComponent(PythonPanelHostComponent);
        fixture.detectChanges();
        const valueInput: HTMLInputElement = fixture.nativeElement.querySelector('.value-field-wrapper input');
        valueInput.dispatchEvent(new FocusEvent('focus'));
        valueInput.value = '.my_object.';
        valueInput.dispatchEvent(new Event('input'));
        fixture.detectChanges();

        valueInput.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true }));
        fixture.detectChanges();

        expect(fixture.componentInstance.form.value.input_map).toEqual([
            { key: 'user', value: 'variables.my_object.user_id' },
        ]);
        fixture.destroy();
    });
});

// The Python node panel in Test mode, with a saved node whose Run the panel may block.
@Component({
    imports: [ReactiveFormsModule, InputMapComponent],
    template: `<form [formGroup]="form">
        <app-input-map
            [testMode]="true"
            [showTestMode]="true"
            [pythonNodeId]="31"
            [runTestBlocker]="blocker()"
            (runTest)="runs.push($event)"
        />
    </form>`,
})
class PythonPanelTestModeHostComponent {
    readonly form: FormGroup = new FormBuilder().group({
        input_map: inputListOf([['count', 'variables.count']]),
        test_input: inputListOf([['count', '3']]),
    });
    readonly blocker = signal<string | null>(null);
    readonly runs: Record<string, string>[] = [];
}

describe('InputMapComponent test Run', () => {
    it('runs with the test values, and not while the panel blocks it', () => {
        configure([{ provide: GraphSessionService, useValue: {} }]);
        const fixture = TestBed.createComponent(PythonPanelTestModeHostComponent);
        fixture.detectChanges();
        const runButton = (): HTMLButtonElement =>
            Array.from(
                (fixture.nativeElement as HTMLElement).querySelectorAll<HTMLButtonElement>('.test-mode-actions button')
            ).find((button) => button.textContent?.trim() === 'Run test')!;

        runButton().click();
        fixture.componentInstance.blocker.set('Click Save to run your latest code changes');
        fixture.detectChanges();
        runButton().click();

        expect(runButton().disabled).toBe(true);
        expect(fixture.componentInstance.runs).toEqual([{ count: '3' }]);
    });
});

// The Python node panel of a saved node, which looks up the node's last successful session by the node's run name.
@Component({
    imports: [ReactiveFormsModule, InputMapComponent],
    template: `<form [formGroup]="form">
        <app-input-map
            [graphId]="7"
            [pythonNodeId]="42"
            [nodeName]="'Py'"
            [nodeNumber]="nodeNumber()"
        />
    </form>`,
})
class SavedPythonNodePanelHostComponent {
    readonly form: FormGroup = new FormBuilder().group({
        input_map: inputListOf([['count', 'variables.count']]),
        test_input: new FormArray([]),
    });
    readonly nodeNumber = signal<number | undefined>(undefined);
}

describe('InputMapComponent last successful session lookup', () => {
    it('searches sessions by the run name, again under the new name once the node gets a number', () => {
        configure([
            provideHttpClient(),
            provideHttpClientTesting(),
            { provide: ConfigService, useValue: { apiUrl: '/api/' } },
        ]);
        const http = TestBed.inject(HttpTestingController);
        const fixture = TestBed.createComponent(SavedPythonNodePanelHostComponent);
        const searchedNodeNames = (): (string | null)[] =>
            http
                .match((request) => request.url === '/api/sessions/')
                .map((request) => request.request.params.get('node_name'));

        fixture.detectChanges();
        expect(searchedNodeNames()).toEqual(['Py #42']);

        fixture.componentInstance.nodeNumber.set(2);
        fixture.detectChanges();
        expect(searchedNodeNames()).toEqual(['Py #2 #42']);
    });
});

// A panel's form whose Input List has a single named row, with the Test mode switch shown.
@Component({
    imports: [ReactiveFormsModule, InputMapComponent],
    template: `<form [formGroup]="form">
        <app-input-map
            [showTestMode]="true"
            [testMode]="testMode()"
            (testModeChange)="testMode.set($event)"
        />
    </form>`,
})
class SingleRowHostComponent {
    readonly testMode = signal(false);
    readonly form: FormGroup = new FormBuilder().group({
        input_map: inputListOf([['user', 'variables.user']]),
        test_input: new FormArray([]),
    });
}

describe('InputMapComponent removing the only row', () => {
    // Leaving Test mode rebuilds the Input List from the test rows; a removed row must not come back.
    it('saves an empty Input List after the only row is removed in Test mode and Test mode is left', () => {
        configure([{ provide: GraphSessionService, useValue: {} }]);
        const fixture = TestBed.createComponent(SingleRowHostComponent);
        fixture.detectChanges();
        const inputMap = fixture.debugElement.query(By.directive(InputMapComponent))
            .componentInstance as InputMapComponent;

        inputMap.onTestModeToggle(true);
        fixture.detectChanges();
        (fixture.nativeElement as HTMLElement)
            .querySelector<HTMLButtonElement>('button[aria-label="Remove input"]')!
            .click();
        fixture.detectChanges();
        inputMap.onTestModeToggle(false);
        fixture.detectChanges();

        expect(fixture.componentInstance.form.value.input_map).toEqual([]);
    });
});

// A read-only Input List showing a version (the version preview), with what a restore does to each row.
@Component({
    imports: [ReactiveFormsModule, InputMapComponent],
    template: `<form [formGroup]="form">
        <app-input-map
            [readonly]="true"
            [rowChanges]="rowChanges()"
        />
    </form>`,
})
class VersionInputListHostComponent {
    readonly rowChanges = signal<MapKeyChange[] | null>(null);
    readonly form: FormGroup = new FormBuilder().group({
        input_map: inputListOf([
            ['user', 'variables.account'],
            ['fresh', 'variables.fresh'],
            ['kept', 'variables.kept'],
        ]),
        test_input: new FormArray([]),
    });
}

describe('InputMapComponent rows on the Changes tab of a version preview', () => {
    const ROW_MARKS: [className: string, mark: string][] = [
        ['diff-field-mark--shown', ' (changed)'],
        ['readonly-row--added', ' (added)'],
        ['readonly-row--removed', ' (removed)'],
    ];

    /** Renders the version's rows with the restore's row changes; returns each row with its diff mark. */
    function rowsShown(rowChanges: MapKeyChange[], versionRows?: [key: string, value: string][]): string[] {
        TestBed.configureTestingModule({ providers: [...SHARED_PROVIDERS, provideChangesTabDiff()] });
        TestBed.overrideComponent(InputMapComponent, {
            set: {
                imports: [ReactiveFormsModule, NgTemplateOutlet, DiffFieldMarkComponent, MatTooltip],
                schemas: [CUSTOM_ELEMENTS_SCHEMA],
            },
        });
        const fixture = TestBed.createComponent(VersionInputListHostComponent);
        if (versionRows) fixture.componentInstance.form.setControl('input_map', inputListOf(versionRows));
        fixture.componentInstance.rowChanges.set(rowChanges);
        fixture.detectChanges();
        return Array.from(
            (fixture.nativeElement as HTMLElement).querySelectorAll<HTMLElement>('.readonly-row'),
            (row) => {
                const cells = Array.from(row.querySelectorAll('.readonly-cell'), (cell) =>
                    cell.textContent?.replace(/\s+/g, ' ').trim()
                );
                const mark = ROW_MARKS.find(([className]) => row.classList.contains(className))?.[1] ?? '';
                return `${cells.join(' = ')}${mark}`;
            }
        );
    }

    it('marks each row with what a restore does to it, and lists the rows a restore removes last', () => {
        expect(
            rowsShown([
                { key: 'fresh', status: 'added', current: null, version: 'variables.fresh' },
                { key: 'user', status: 'changed', current: 'variables.user', version: 'variables.account' },
                { key: 'gone', status: 'deleted', current: 'variables.gone', version: null },
            ])
        ).toEqual([
            'user = variables.account (changed)',
            'Restore adds this input: fresh = variables.fresh (added)',
            'kept = variables.kept',
            'Restore removes this input: gone = variables.gone (removed)',
        ]);
    });

    it('shows only the rows a restore removes when the version has none (no blank row above them)', () => {
        // A panel's form holds one blank pair when the node has no input list.
        expect(
            rowsShown([{ key: 'gone', status: 'deleted', current: 'variables.gone', version: null }], [['', '']])
        ).toEqual(['Restore removes this input: gone = variables.gone (removed)']);
    });
});
