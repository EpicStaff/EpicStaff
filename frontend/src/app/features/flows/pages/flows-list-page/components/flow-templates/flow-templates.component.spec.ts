// Pins the Templates tab of the Flows page: the example catalog filtered by a catalog label and by the page's search,
// sorted by catalog order or by name, and each card's "Save as flow" button gated by the user's flow permissions.
// Component layer: the Flows page with this tab in its outlet (the search box is page state shared with My Flows),
// acting through the DOM; the backend played by HttpTestingController.
import { Dialog, DialogRef } from '@angular/cdk/dialog';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { Component, CUSTOM_ELEMENTS_SCHEMA, DebugElement, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { MatTooltip } from '@angular/material/tooltip';
import { provideRouter, Router, withComponentInputBinding } from '@angular/router';
import { RouterTestingHarness } from '@angular/router/testing';
import { ActionCode, ActivePermissions, ResourceCode } from '@shared/models';
import { EMPTY } from 'rxjs';
import type { MockInstance } from 'vitest';

import { ActiveOrgService } from '../../../../../../services/auth/active-org.service';
import { PermissionsService } from '../../../../../../services/auth/permissions.service';
import { ConfigService } from '../../../../../../services/config';
import { RecycleBinSettingsService } from '../../../../../../services/recycle-bin';
import { ImportFlowOptionsPopoverComponent } from '../../../../components/import-flow-options-popover/import-flow-options-popover.component';
import { FlowsListPageComponent } from '../../flows-list-page.component';
import { FlowTemplatesComponent } from './flow-templates.component';

const EXAMPLES_URL = '/api/example-flows/';
const EXAMPLE_LABELS_URL = '/api/example-flow-labels/';
const ORGANIZATION_LABELS_URL = '/api/labels/';
const FLOWS_URL = '/api/graph-light/';

interface ExampleListItem {
    slug: string;
    name: string;
    description: string;
    label_ids: number[];
    order: number;
    has_trigger_nodes: boolean;
}

interface ExampleLabel {
    id: number;
    name: string;
    color: string;
    order: number;
}

const GETTING_STARTED: ExampleLabel = { id: 1, name: 'Getting started', color: 'purple', order: 0 };
const SUPPORT: ExampleLabel = { id: 2, name: 'Support', color: 'blue', order: 1 };

function example(order: number, name: string, labelIds: number[], hasTriggerNodes = false): ExampleListItem {
    return {
        slug: name.toLowerCase().replaceAll(' ', '-'),
        name,
        description: 'An example flow.',
        label_ids: labelIds,
        order,
        has_trigger_nodes: hasTriggerNodes,
    };
}

function emptyPage(): { count: number; next: null; previous: null; results: never[] } {
    return { count: 0, next: null, previous: null, results: [] };
}

@Component({ template: '' })
class StandInComponent {}

// jsdom has no ResizeObserver; the overflow directives in the header only need it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

let harness: RouterTestingHarness;
let http: HttpTestingController;
let dialogOpen: MockInstance<Dialog['open']>;
let catalog: { examples: ExampleListItem[]; labels: ExampleLabel[] };

/** Opens Flows → Templates for a user holding `flowActions` on flows, with `examples` and `labels` in the catalog. */
async function openTemplatesTab(
    examples: ExampleListItem[],
    labels: ExampleLabel[],
    flowActions: ActionCode[] | '*' = '*'
): Promise<void> {
    vi.stubGlobal('ResizeObserver', ResizeObserverStub);
    localStorage.clear();
    catalog = { examples, labels };
    TestBed.configureTestingModule({
        providers: [
            provideRouter(
                [
                    {
                        path: 'flows',
                        component: FlowsListPageComponent,
                        children: [
                            { path: 'my', component: StandInComponent },
                            { path: 'templates', component: FlowTemplatesComponent },
                        ],
                    },
                    { path: 'flows/templates/:slug', component: StandInComponent },
                ],
                withComponentInputBinding()
            ),
            provideHttpClient(),
            provideHttpClientTesting(),
            { provide: ConfigService, useValue: { apiUrl: '/api/' } },
            { provide: ActiveOrgService, useValue: { activeOrgId: () => 1 } },
            { provide: RecycleBinSettingsService, useValue: { retentionDays: signal(7) } },
        ],
    });
    // On the prototype, so it is the Dialog any injector hands out, also a standalone component's DialogModule.
    dialogOpen = vi.spyOn(Dialog.prototype, 'open').mockReturnValue({ closed: EMPTY } as unknown as DialogRef);
    TestBed.overrideComponent(FlowsListPageComponent, {
        remove: { imports: [ImportFlowOptionsPopoverComponent] },
        add: { schemas: [CUSTOM_ELEMENTS_SCHEMA] },
    });
    TestBed.inject(PermissionsService).setActivePermissions({
        org_id: 1,
        is_superadmin: false,
        role: null,
        permissions:
            flowActions === '*' ? '*' : ({ [ResourceCode.Flows]: flowActions } as ActivePermissions['permissions']),
    });
    http = TestBed.inject(HttpTestingController);
    harness = await RouterTestingHarness.create();
    await harness.navigateByUrl('/flows/templates');
    await vi.waitFor(() => {
        answerPendingRequests();
        expect(shownExampleNames()).toEqual(examples.map((item) => item.name));
    });
}

/** Answers whatever the page and the tab have asked for so far: the catalog, and no flows or labels of the org. */
function answerPendingRequests(): void {
    const answers: Record<string, object> = {
        [EXAMPLES_URL]: catalog.examples,
        [EXAMPLE_LABELS_URL]: catalog.labels,
        [ORGANIZATION_LABELS_URL]: emptyPage(),
        [FLOWS_URL]: emptyPage(),
    };
    for (const request of http.match((candidate) => candidate.url in answers)) {
        if (!request.cancelled) request.flush(answers[request.request.url]);
    }
    harness.detectChanges();
}

function page(): HTMLElement {
    return harness.routeNativeElement!;
}

/** The names of the example cards shown, in the order they are shown. */
function shownExampleNames(): string[] {
    const text = page().textContent ?? '';
    return catalog.examples
        .map((item) => ({ name: item.name, at: text.indexOf(item.name) }))
        .filter(({ at }) => at >= 0)
        .sort((first, second) => first.at - second.at)
        .map(({ name }) => name);
}

function path(): string {
    return TestBed.inject(Router).url.split('?')[0];
}

afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
    localStorage.clear();
});

describe('FlowTemplatesComponent catalog', () => {
    const REPLY = example(0, 'Reply to tickets', [SUPPORT.id]);
    const ESCALATE = example(1, 'Escalate a ticket', [SUPPORT.id]);
    const ANSWER = example(2, 'Answer from docs', [SUPPORT.id]);
    const SUMMARY = example(3, 'Ticket summary', [GETTING_STARTED.id]);

    function pickLabel(name: string): void {
        const row = Array.from(
            page().querySelectorAll<HTMLElement>('app-label-sidebar [data-test="label-sidebar-item"]')
        ).find((candidate) => candidate.querySelector('.label-name')?.textContent?.trim() === name);
        expect(row, `the label "${name}" in the sidebar`).toBeDefined();
        row!.click();
        harness.detectChanges();
    }

    function search(term: string): void {
        const input = page().querySelector<HTMLInputElement>('[data-test="flows-search-input"] input')!;
        input.value = term;
        input.dispatchEvent(new Event('input'));
        harness.detectChanges();
    }

    function pickSort(option: string): void {
        const trigger = Array.from(page().querySelectorAll<HTMLButtonElement>('button[aria-haspopup="menu"]')).find(
            (candidate) => /Sort|Catalog order|Name A–Z/.test(candidate.textContent ?? '')
        );
        expect(trigger, 'the Sort button').toBeDefined();
        trigger!.click();
        harness.detectChanges();
        const item = Array.from(
            document.querySelectorAll<HTMLElement>('[role="menuitemradio"], [role="menuitem"], [role="option"]')
        ).find((candidate) => candidate.textContent?.trim() === option);
        expect(item, `the Sort option "${option}"`).toBeDefined();
        item!.click();
        harness.detectChanges();
    }

    it('shows the cards of the picked label that match the search, by name or in catalog order', async () => {
        await openTemplatesTab([REPLY, ESCALATE, ANSWER, SUMMARY], [GETTING_STARTED, SUPPORT]);

        pickLabel('Support');
        expect(shownExampleNames()).toEqual(['Reply to tickets', 'Escalate a ticket', 'Answer from docs']);
        search('ticket');
        // The page applies the search after its debounce; the fixture renders only when asked.
        await vi.waitFor(() => {
            harness.detectChanges();
            expect(shownExampleNames()).toEqual(['Reply to tickets', 'Escalate a ticket']);
        });

        pickSort('Name A–Z');
        expect(shownExampleNames()).toEqual(['Escalate a ticket', 'Reply to tickets']);

        pickSort('Catalog order');
        expect(shownExampleNames()).toEqual(['Reply to tickets', 'Escalate a ticket']);
    });
});

describe('FlowTemplatesComponent "Save as flow"', () => {
    const PLAIN = example(0, 'Summarize a text', []);
    const WITH_TRIGGERS = example(0, 'Answer webhook calls', [], true);

    function saveAsFlowButton(): HTMLButtonElement {
        const button = Array.from(page().querySelectorAll<HTMLButtonElement>('button')).find(
            (candidate) => candidate.textContent?.trim() === 'Save as flow'
        );
        expect(button, 'the card\'s "Save as flow" button').toBeDefined();
        return button!;
    }

    /** The tooltips shown on the button or on what wraps it (a disabled button gets no mouse events). */
    function tooltipsOver(button: HTMLElement): string[] {
        const messages: string[] = [];
        let element: DebugElement | null = harness.routeDebugElement!.query(
            (candidate) => candidate.nativeElement === button
        );
        while (element) {
            if (element.providerTokens.includes(MatTooltip)) {
                const tooltip = element.injector.get(MatTooltip);
                if (!tooltip.disabled && tooltip.message) messages.push(tooltip.message);
            }
            element = element.parent;
        }
        return messages;
    }

    function isDisabled(button: HTMLButtonElement): boolean {
        return button.disabled || button.getAttribute('aria-disabled') === 'true';
    }

    it.each([
        {
            case: 'without flows: create, it is disabled with the create reason',
            flowActions: [ActionCode.Read],
            item: PLAIN,
            refusal: 'create',
        },
        {
            case: 'without flows: create nor flows: use, the create reason wins on an example with trigger nodes',
            flowActions: [ActionCode.Read],
            item: WITH_TRIGGERS,
            refusal: 'create',
        },
        {
            case: 'with flows: create but not flows: use, it is disabled on an example with trigger nodes',
            flowActions: [ActionCode.Read, ActionCode.Create],
            item: WITH_TRIGGERS,
            refusal: 'use',
        },
        {
            case: 'with flows: create but not flows: use, it opens the dialog on an example without trigger nodes',
            flowActions: [ActionCode.Read, ActionCode.Create],
            item: PLAIN,
            refusal: null,
        },
    ])('$case', async ({ flowActions, item, refusal }) => {
        await openTemplatesTab([item], [], flowActions);
        const button = saveAsFlowButton();

        const reasons = tooltipsOver(button).join(' ');
        button.click();
        harness.detectChanges();

        if (refusal === null) {
            expect(isDisabled(button)).toBe(false);
            expect(dialogOpen).toHaveBeenCalledOnce();
            expect(dialogOpen.mock.calls[0][1]).toEqual(expect.objectContaining({ data: { slug: item.slug } }));
        } else {
            expect(isDisabled(button)).toBe(true);
            expect(reasons).toMatch(refusal === 'create' ? /create/i : /trigger/i);
            if (refusal === 'create') expect(reasons).not.toMatch(/trigger/i);
            expect(dialogOpen).not.toHaveBeenCalled();
        }
        // A navigation would have started by now.
        await new Promise((resolve) => setTimeout(resolve));
        expect(path()).toBe('/flows/templates');
    });

    it('opens the example canvas when the card is clicked anywhere else', async () => {
        await openTemplatesTab([PLAIN], []);
        const cardName = Array.from(page().querySelectorAll<HTMLElement>('*'))
            .filter((element) => element.textContent?.trim() === PLAIN.name)
            .at(-1)!;

        cardName.click();

        await vi.waitFor(() => expect(path()).toBe('/flows/templates/summarize-a-text'));
        expect(dialogOpen).not.toHaveBeenCalled();
    });
});
