import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { NO_ERRORS_SCHEMA } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { ConfirmationDialogService } from '@shared/components';
import { GetDefaultModelsResponse, NodeType } from '@shared/models';
import { DefaultModelsStorageService } from '@shared/services';
import { of } from 'rxjs';

import { PermissionsService } from '../../../../services/auth/permissions.service';
import { ClassificationDecisionTableNodeModel } from '../../../core/models/node.model';
import { FLOW_EDITOR_PREVIEW } from '../../../core/providers/flow-editor-preview.token';
import { FlowService } from '../../../services/flow.service';
import { mapDecisionTableNodeToModel } from '../../../utils/load/nodes/decision-table-node.mapper';
import { liveDecisionTable } from '../../../utils/testing/live-graph.fixture';
import { DecisionTableGridComponent } from './decision-table-grid/decision-table-grid.component';
import { DecisionTableNodePanelComponent } from './decision-table-node-panel.component';

/*
 * Converting a decision table to a classification decision table: the new table starts on the organization's default
 * Classification Decision Table LLM when there is one. The grid is left out; the defaults come from the backend
 * through `HttpTestingController`.
 */

function defaultModels(cdtDefault: number | null): GetDefaultModelsResponse {
    return {
        id: 1,
        agent_llm_config: null,
        flow_assistant_llm_config: null,
        cdt_llm_config: cdtDefault,
        embedding_config: null,
        voice_llm_config: null,
        transcription_llm_config: null,
    };
}

/** jsdom has no ResizeObserver, which the overflow tooltips of the panel's selects need. */
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

describe('DecisionTableNodePanelComponent converting to a classification decision table', () => {
    beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
    afterEach(() => vi.unstubAllGlobals());

    let fixture: ComponentFixture<DecisionTableNodePanelComponent>;
    let flowService: FlowService;

    /** The panel of a decision table; the organization's defaults already loaded, or still loading. */
    function open(orgDefaults: { cdtDefault: number | null } | 'loading'): void {
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: FLOW_EDITOR_PREVIEW, useValue: false },
                { provide: PermissionsService, useValue: { can: () => true, isActivePermissionsLoaded: () => true } },
                // The user confirms the conversion.
                { provide: ConfirmationDialogService, useValue: { confirm: () => of(true) } },
            ],
        });
        TestBed.overrideComponent(DecisionTableNodePanelComponent, {
            remove: { imports: [DecisionTableGridComponent] },
            add: { schemas: [NO_ERRORS_SCHEMA] },
        });
        if (orgDefaults !== 'loading') {
            TestBed.inject(DefaultModelsStorageService).updateModelsInStorage(defaultModels(orgDefaults.cdtDefault));
        }
        const decisionTable = mapDecisionTableNodeToModel(liveDecisionTable);
        flowService = TestBed.inject(FlowService);
        flowService.setFlow({ nodes: [decisionTable], connections: [] });
        fixture = TestBed.createComponent(DecisionTableNodePanelComponent);
        fixture.componentRef.setInput('node', decisionTable);
        fixture.detectChanges();
    }

    function clickConvert(): void {
        Array.from(fixture.nativeElement.querySelectorAll('button') as NodeListOf<HTMLButtonElement>)
            .find((button) => button.textContent?.trim() === 'Convert to CDT')!
            .click();
        fixture.detectChanges();
    }

    /** The Default LLM of each classification decision table on the canvas. */
    function canvasTablesDefaultLlm(): unknown[] {
        return flowService
            .nodes()
            .filter((node) => node.type === NodeType.CLASSIFICATION_TABLE)
            .map((node) => {
                const table = (node as ClassificationDecisionTableNodeModel).data.table;
                return {
                    default_llm_config: table.default_llm_config,
                    use_default_llm_config: table.use_default_llm_config,
                };
            });
    }

    it.each([
        { case: 'has a default', cdtDefault: 6, expected: { default_llm_config: null, use_default_llm_config: true } },
        { case: 'has none', cdtDefault: null, expected: { default_llm_config: null, use_default_llm_config: false } },
    ])(
        'starts the new table on the organization default only when the organization $case',
        ({ cdtDefault, expected }) => {
            open({ cdtDefault });

            clickConvert();

            expect(canvasTablesDefaultLlm()).toEqual([expected]);
        }
    );

    it('converts once defaults still loading arrive, starting the new table on the default', () => {
        open('loading');

        clickConvert();
        expect(canvasTablesDefaultLlm()).toEqual([]);
        TestBed.inject(HttpTestingController)
            .expectOne((request) => request.url.endsWith('default-models/'))
            .flush(defaultModels(6));

        expect(canvasTablesDefaultLlm()).toEqual([{ default_llm_config: null, use_default_llm_config: true }]);
    });
});
