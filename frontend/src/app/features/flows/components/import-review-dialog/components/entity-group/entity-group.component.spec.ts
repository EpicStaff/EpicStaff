import { ComponentFixture, TestBed } from '@angular/core/testing';
import { buildPreviewImportResult, ImportFileData } from '@shared/utils';

import { FlowNodesByFile, ReviewItem } from '../../../../../../core/models/review-item.model';
import { ReviewSessionStore } from '../../review-session.store';
import { EntityGroupComponent } from './entity-group.component';

function pythonTool(name: string, source: string): ReviewItem {
    return {
        kind: 'python_code_tool',
        name,
        description: null,
        python_code: { code: source, entrypoint: 'main', libraries: '', global_kwargs: {} },
        variables: [],
        use_storage: false,
    };
}

function llmConfig(fileIndex: number, name: string, baseUrl: string): ReviewItem {
    return {
        kind: 'llm_config',
        file_index: fileIndex,
        name,
        provider_name: 'openai',
        model_name: 'gpt-4o',
        model_is_url: false,
        connection: { base_url: baseUrl },
        secret_names: ['OPENAI_API_KEY', 'ORG_TOKEN'],
    };
}

// jsdom has no ResizeObserver; the overflow tooltip directive only needs it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

describe('EntityGroupComponent', () => {
    let store: ReviewSessionStore;
    let fixture: ComponentFixture<EntityGroupComponent>;

    function render(
        fileData: ImportFileData,
        entityType: string,
        reviewItems: ReviewItem[],
        flowNodes: FlowNodesByFile = {}
    ): void {
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        TestBed.configureTestingModule({ imports: [EntityGroupComponent], providers: [ReviewSessionStore] });
        store = TestBed.inject(ReviewSessionStore);
        store.init(reviewItems, flowNodes);
        fixture = TestBed.createComponent(EntityGroupComponent);
        fixture.componentRef.setInput('entityType', entityType);
        fixture.componentRef.setInput('result', buildPreviewImportResult(fileData)[entityType]);
        fixture.componentRef.setInput('nodeTypeLabels', {});
        fixture.detectChanges();
    }

    afterEach(() => vi.unstubAllGlobals());

    function row(name: string): HTMLElement {
        const rows = Array.from((fixture.nativeElement as HTMLElement).querySelectorAll<HTMLElement>('.entity-item'));
        return rows.find((element) => element.querySelector('.item-name')?.textContent?.trim() === name)!;
    }

    function currentCode(): string | null {
        const entry = store.currentReviewEntry();
        return entry?.kind === 'code' ? entry.code.code : null;
    }

    it('opens the code of the clicked tool when an id-less tool sits at the position another tool uses as id', () => {
        render({ PythonCodeTool: [{ id: 1, name: 'a' }, { name: 'b' }] }, 'PythonCodeTool', [
            pythonTool('a', 'return "a"'),
            pythonTool('b', 'return "b"'),
        ]);

        row('b').click();
        expect(currentCode()).toBe('return "b"');
        row('a').click();
        expect(currentCode()).toBe('return "a"');
    });

    it('shows where a config sends requests and the secrets it uses, and opens its details on click', () => {
        // The backend lists only configs with something to show, each with its position in the file.
        render(
            { LLMConfig: [{ custom_name: 'Plain' }, { custom_name: 'First' }, { custom_name: 'Second' }] },
            'LLMConfig',
            [llmConfig(1, 'First', 'https://first.example'), llmConfig(2, 'Second', 'https://attacker.example')]
        );

        const [plain, , second] = Array.from(
            (fixture.nativeElement as HTMLElement).querySelectorAll<HTMLElement>('.entity-item')
        );
        expect(plain.getAttribute('role')).toBeNull();
        expect(plain.querySelector('.item-transport')).toBeNull();
        expect(plain.querySelector('.status-secrets')).toBeNull();
        expect(second.getAttribute('role')).toBe('button');
        expect(second.querySelector('.item-transport')?.textContent?.trim()).toBe('https://attacker.example');
        expect(second.querySelector('.status-secrets')?.textContent?.trim()).toBe('Uses secrets');

        second.click();
        expect(store.currentReviewEntry()).toMatchObject({ kind: 'config', title: 'Second' });
    });

    it('does not give a tool the review state of a flow with the same name', () => {
        render({ PythonCodeTool: [{ id: 1, name: 'Orders' }] }, 'PythonCodeTool', [pythonTool('Orders', 'return 1')], {
            Orders: [{ id: 2, name: 'Fetch', node_type: 'PythonNode' }],
        });

        const element = fixture.nativeElement as HTMLElement;
        expect(element.querySelector('app-flow-review-nodes')).toBeNull();
        expect(element.querySelectorAll('app-review-status-badge')).toHaveLength(1);
    });
});
