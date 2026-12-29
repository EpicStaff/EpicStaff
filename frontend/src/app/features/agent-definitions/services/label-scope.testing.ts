import { signal, WritableSignal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { CreateLabelRequest, LabelColor, LabelDto, PatchLabelRequest } from '@shared/models';
import { Observable, of, Subject } from 'rxjs';

import { ToastService } from '../../../services/notifications';
import { AgentLabelsApiService } from './agent-labels-api.service';
import { AgentLabelsStorageService } from './agent-labels-storage.service';
import { LabelledItem, LabelScope } from './label-scope';

export const SALES = 1;
export const ENTERPRISE = 2;
export const SUPPORT = 3;

export function labelDto(id: number, name: string, parent: number | null = null, fullPath = name): LabelDto {
    return { id, name, parent, full_path: fullPath, created_at: '', metadata: { color: LabelColor.Default } };
}

/** "Sales" with its child "Enterprise", and "Support". */
export const SALES_TREE: LabelDto[] = [
    labelDto(SALES, 'Sales'),
    labelDto(ENTERPRISE, 'Enterprise', SALES, 'Sales/Enterprise'),
    labelDto(SUPPORT, 'Support'),
];

/** The label endpoint: each write is answered when the test pushes to its subject. */
export class FakeLabelsApi {
    created = new Subject<LabelDto>();
    patched = new Subject<LabelDto>();
    deleted = new Subject<void>();
    readonly createBodies: CreateLabelRequest[] = [];
    readonly patchBodies: Array<[number, PatchLabelRequest]> = [];

    constructor(private readonly labels: LabelDto[]) {}

    getLabels(): Observable<LabelDto[]> {
        return of(this.labels);
    }
    createLabel(body: CreateLabelRequest): Observable<LabelDto> {
        this.createBodies.push(body);
        return this.created;
    }
    patchLabel(id: number, body: PatchLabelRequest): Observable<LabelDto> {
        this.patchBodies.push([id, body]);
        return this.patched;
    }
    deleteLabel(): Observable<void> {
        return this.deleted;
    }
}

export interface LabelScopeHarness {
    scope: LabelScope;
    api: FakeLabelsApi;
    items: WritableSignal<LabelledItem[]>;
    /** Each item save sent, in order, with the subject that answers it. */
    saves: Array<{ key: string; labelIds: number[]; reply: Subject<unknown> }>;
    toast: { success: ReturnType<typeof vi.fn>; error: ReturnType<typeof vi.fn> };
}

/**
 * A real LabelScope over the real label store, with a fake label endpoint holding `labels` and items saved through
 * `saves`. Configures the TestBed: add more providers with `providers`.
 */
export function labelScopeHarness(
    initial: LabelledItem[],
    labels: LabelDto[] = SALES_TREE,
    providers: unknown[] = []
): LabelScopeHarness {
    const api = new FakeLabelsApi(labels);
    const toast = { success: vi.fn(), error: vi.fn() };
    TestBed.configureTestingModule({
        providers: [
            { provide: AgentLabelsApiService, useValue: api },
            { provide: ToastService, useValue: toast },
            ...(providers as never[]),
        ],
    });
    const items = signal<LabelledItem[]>(initial);
    const saves: LabelScopeHarness['saves'] = [];
    const scope = TestBed.runInInjectionContext(
        () =>
            new LabelScope(TestBed.inject(AgentLabelsStorageService), {
                items,
                setLocal: (next) =>
                    items.update((list) =>
                        list.map((item) => {
                            const labelIds = next.get(item.key);
                            return labelIds ? { ...item, labelIds } : item;
                        })
                    ),
                save: (key, labelIds) => {
                    const reply = new Subject<unknown>();
                    saves.push({ key, labelIds, reply });
                    return reply;
                },
                noun: { one: 'agent', many: 'agents' },
            })
    );
    scope.load();
    return { scope, api, items, saves, toast };
}

/** jsdom has no ResizeObserver; the popover footer's buttons (collapse-on-overflow) only need it to exist. */
export function stubResizeObserver(): void {
    beforeEach(() =>
        vi.stubGlobal(
            'ResizeObserver',
            class {
                observe(): void {}
                unobserve(): void {}
                disconnect(): void {}
            }
        )
    );
    afterEach(() => vi.unstubAllGlobals());
}
