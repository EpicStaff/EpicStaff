// Pins "Save as flow and try in chat" on an example: who is offered it, the requests that save the example and create
// its desk, what the browser remembers per user and organization, and how a later visit reads that record back.
// Service layer: the real service, router and permissions; the backend played by HttpTestingController.
import { HttpRequest, provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting, TestRequest } from '@angular/common/http/testing';
import { Component, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { provideRouter, Router } from '@angular/router';
import { ActionCode, ResourceCode } from '@shared/models';
import { firstValueFrom } from 'rxjs';

import { ActiveOrgService } from '../../../services/auth/active-org.service';
import { PermissionsService } from '../../../services/auth/permissions.service';
import { ProfileService } from '../../../services/auth/profile.service';
import { ConfigService } from '../../../services/config';
import { ExampleFlowDetail, ExampleFlowRequirements } from '../models/example-flow.model';
import { GraphVersionSnapshot } from '../models/graph-version-preview.model';
import { ExampleChatTryService, ExampleChatTryStart, ExampleChatTryState } from './example-chat-try.service';

@Component({ template: '' })
class StandInComponent {}

const SLUG = 'summarize-a-text';
// The record of user 7 in organization 1.
const RECORD_KEY = 'example-chat-try:7:1';
const SAVE_OPTIONS_URL = '/api/example-flows/summarize-a-text/save-options/';
const SAVE_AS_FLOW_URL = '/api/example-flows/summarize-a-text/save-as-flow/';
const BINDINGS_URL = '/chat/operator/v1/bindings';
// Matched without its query: a cache-busting parameter is the service's own business.
const isFlowRead = (request: HttpRequest<unknown>): boolean =>
    request.method === 'GET' && request.url === '/api/graphs/12/';

const CHAT_READY_START = { chat_history: [], user_message: 'Our city library has opened a new reading room.' };

function snapshot(startVariables: Record<string, unknown>, outputMap: Record<string, unknown>): GraphVersionSnapshot {
    return {
        nodes: [
            { node_type: 'StartNode', id: 1, node_name: '__start__', variables: startVariables, metadata: {} },
            { node_type: 'EndNode', id: 3, output_map: outputMap, metadata: {} },
        ],
    };
}

const REQUIREMENTS: ExampleFlowRequirements = {
    llm_slots: [{ key: 'summarize', kind: 'agent', label: 'Summarize' }],
    knowledge_slots: [],
    has_trigger_nodes: false,
};

function example(changes: Partial<ExampleFlowDetail> = {}): ExampleFlowDetail {
    return {
        slug: SLUG,
        name: 'Summarize a text',
        description: 'An agent reads the text you give it and writes a short summary.',
        label_ids: [],
        order: 0,
        has_trigger_nodes: false,
        flow: snapshot(CHAT_READY_START, { reply: 'variables.reply' }),
        agents: [],
        requirements: REQUIREMENTS,
        ...changes,
    };
}

const desk = (id: string, graphId: number, name: string): object => ({ id, org_id: 1, graph_id: graphId, name });

type TryRecord = { flowId: number; saveVersion: number; deskId: string | null };

// All a try needs: save the example, read the organization's default models for it, create desks and open them.
const ALL_ALLOWED: Partial<Record<ResourceCode, ActionCode[]>> = {
    [ResourceCode.Flows]: [ActionCode.Read, ActionCode.Create],
    [ResourceCode.LlmConfigs]: [ActionCode.Read],
    [ResourceCode.Chats]: [ActionCode.Read, ActionCode.Create],
};

describe('ExampleChatTryService', () => {
    const config = { apiUrl: '/api/', chatApiUrl: '/chat/', isChatEnabled: true };
    let http: HttpTestingController;
    let router: Router;
    let service: ExampleChatTryService;

    function grant(permissions: Partial<Record<ResourceCode, ActionCode[]>>): void {
        TestBed.inject(PermissionsService).setActivePermissions({
            org_id: 1,
            is_superadmin: false,
            role: null,
            permissions: permissions as Record<ResourceCode, ActionCode[]>,
        });
    }

    const remember = (record: TryRecord): void => localStorage.setItem(RECORD_KEY, JSON.stringify({ [SLUG]: record }));
    const remembered = (): unknown => JSON.parse(localStorage.getItem(RECORD_KEY) ?? 'null');

    /**
     * Answers save-options with a default model for agents (none for decision tables, which this example does not
     * use), the save as flow 12 (the import suffixed its name) and that flow's read at save_version 3. Returns the save.
     */
    function saveFlow(): TestRequest {
        http.expectOne({ method: 'GET', url: SAVE_OPTIONS_URL }).flush({
            llm_config_ids: [4],
            default_llm_config_ids: { agent: 4, cdt: null },
            knowledge: {},
        });
        const save = http.expectOne({ method: 'POST', url: SAVE_AS_FLOW_URL });
        save.flush({ flow_id: 12, name: 'Summarize a text (2)', needs_environment_build: false });
        http.expectOne(isFlowRead).flush({ id: 12, name: 'Summarize a text (2)', save_version: 3 });
        return save;
    }

    beforeEach(() => {
        localStorage.clear();
        config.isChatEnabled = true;
        TestBed.configureTestingModule({
            providers: [
                provideRouter([{ path: 'chat-bindings/:bindingId', component: StandInComponent }]),
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: config },
                { provide: ProfileService, useValue: { currentUserSignal: signal({ id: 7 }) } },
            ],
        });
        TestBed.inject(ActiveOrgService).set(1);
        grant(ALL_ALLOWED);
        http = TestBed.inject(HttpTestingController);
        router = TestBed.inject(Router);
        service = TestBed.inject(ExampleChatTryService);
    });

    afterEach(() => {
        http.verify();
        localStorage.clear();
    });

    describe('canTry', () => {
        it.each<{ case: string; given?: () => void; candidate: ExampleFlowDetail; expected: boolean }>([
            { case: 'everything is allowed', candidate: example(), expected: true },
            {
                case: 'Conversations are off',
                given: () => (config.isChatEnabled = false),
                candidate: example(),
                expected: false,
            },
            {
                case: 'the user may not create desks',
                given: () =>
                    grant({
                        ...ALL_ALLOWED,
                        [ResourceCode.Chats]: [ActionCode.Read, ActionCode.Use, ActionCode.Update],
                    }),
                candidate: example(),
                expected: false,
            },
            {
                case: 'the user may create desks but not open Conversations',
                given: () => grant({ ...ALL_ALLOWED, [ResourceCode.Chats]: [ActionCode.Create] }),
                candidate: example(),
                expected: false,
            },
            {
                case: 'the user may not create flows',
                given: () => grant({ ...ALL_ALLOWED, [ResourceCode.Flows]: [ActionCode.Read, ActionCode.Use] }),
                candidate: example(),
                expected: false,
            },
            {
                // The save is refused without it: the default models are read from the organization's configs.
                case: 'the user may not read AI model configs',
                given: () => grant({ ...ALL_ALLOWED, [ResourceCode.LlmConfigs]: [] }),
                candidate: example(),
                expected: false,
            },
            {
                case: 'the example does not meet the chat contract',
                candidate: example({ flow: snapshot({ text: '' }, { summary: 'variables.summary' }) }),
                expected: false,
            },
            {
                case: 'the example needs a knowledge source',
                candidate: example({
                    requirements: {
                        ...REQUIREMENTS,
                        knowledge_slots: [{ key: 'documents', label: 'Documents', rag_type: 'naive' }],
                    },
                }),
                expected: false,
            },
        ])('is $expected when $case', ({ given, candidate, expected }) => {
            given?.();
            expect(service.canTry(candidate)).toBe(expected);
        });
    });

    describe('saveAndTry', () => {
        it('saves the example, creates a desk for the saved flow, remembers both and opens a test chat on it', async () => {
            const outcomes: ExampleChatTryStart[] = [];
            service.saveAndTry(example()).subscribe((outcome) => outcomes.push(outcome));

            const save = saveFlow();
            const deskCreate = http.expectOne({ method: 'POST', url: BINDINGS_URL });
            deskCreate.flush(desk('d1', 12, 'Summarize a text (2)'));

            expect(save.request.body).toEqual({
                name: 'Summarize a text',
                label_ids: [],
                llm_config: 'use-default',
                llm_overrides: {},
                knowledge: {},
            });
            // Named after the flow as saved, room for long test messages; the server's defaults for everything else,
            // so no allowed websites.
            expect(deskCreate.request.body).toEqual({
                name: 'Summarize a text (2)',
                graph_id: 12,
                max_message_length: 50000,
            });
            expect(remembered()).toEqual({ [SLUG]: { flowId: 12, saveVersion: 3, deskId: 'd1' } });
            await vi.waitFor(() => expect(router.url).toBe('/chat-bindings/d1'));
            expect(router.lastSuccessfulNavigation()?.extras.state).toEqual({ startTestChat: true });
            expect(outcomes).toEqual(['started']);
        });

        it('saves nothing when a model slot the example needs has no default model', () => {
            const outcomes: ExampleChatTryStart[] = [];
            service.saveAndTry(example()).subscribe((outcome) => outcomes.push(outcome));

            http.expectOne({ method: 'GET', url: SAVE_OPTIONS_URL }).flush({
                llm_config_ids: [4],
                default_llm_config_ids: { agent: null, cdt: 4 },
                knowledge: {},
            });

            http.expectNone({ method: 'POST', url: SAVE_AS_FLOW_URL });
            expect(outcomes).toEqual(['needs-model-choice']);
            expect(localStorage.getItem(RECORD_KEY)).toBeNull();
            expect(router.url).toBe('/');
        });

        it('remembers the saved flow without a desk when the desk cannot be created, and fails', () => {
            let failure: unknown;
            service.saveAndTry(example()).subscribe({ error: (error: unknown) => (failure = error) });

            saveFlow();
            http.expectOne({ method: 'POST', url: BINDINGS_URL }).flush(
                { detail: 'Server error.' },
                { status: 500, statusText: 'Internal Server Error' }
            );

            expect(remembered()).toEqual({ [SLUG]: { flowId: 12, saveVersion: 3, deskId: null } });
            expect(failure).toEqual(expect.objectContaining({ status: 500 }));
            expect(router.url).toBe('/');
        });
    });

    describe('loadState', () => {
        /** Answers the flow read and the desk list in whichever order the service asks for them. */
        function answer(flow: { name: string; save_version: number } | 'gone', desks: object[]): void {
            for (let round = 0; round < 2; round++) {
                for (const request of http.match(isFlowRead)) {
                    if (flow === 'gone')
                        request.flush({ detail: 'Not found.' }, { status: 404, statusText: 'Not Found' });
                    else request.flush({ id: 12, ...flow });
                }
                for (const request of http.match({ method: 'GET', url: BINDINGS_URL })) {
                    if (!request.cancelled) request.flush(desks);
                }
            }
        }

        it('is none without a record, and asks the server nothing', async () => {
            expect(await firstValueFrom(service.loadState(SLUG))).toEqual({ kind: 'none' });
        });

        it.each<{
            case: string;
            record: TryRecord;
            flow: { name: string; save_version: number } | 'gone';
            desks: object[];
            expected: ExampleChatTryState;
        }>([
            {
                case: 'an untouched flow with its recorded desk',
                record: { flowId: 12, saveVersion: 3, deskId: 'd1' },
                flow: { name: 'Summarize a text', save_version: 3 },
                desks: [desk('d1', 12, 'Summarize a text')],
                expected: {
                    kind: 'ready',
                    flow: { id: 12, name: 'Summarize a text' },
                    desk: { id: 'd1', name: 'Summarize a text' },
                },
            },
            {
                case: 'an untouched flow with no recorded desk, and a desk made for it since',
                record: { flowId: 12, saveVersion: 3, deskId: null },
                flow: { name: 'Summarize a text', save_version: 3 },
                desks: [desk('d7', 12, 'Library summaries')],
                expected: {
                    kind: 'ready',
                    flow: { id: 12, name: 'Summarize a text' },
                    desk: { id: 'd7', name: 'Library summaries' },
                },
            },
            {
                case: 'an untouched flow no desk runs',
                record: { flowId: 12, saveVersion: 3, deskId: 'd1' },
                flow: { name: 'Summarize a text', save_version: 3 },
                desks: [desk('d5', 30, 'Support')],
                expected: { kind: 'ready', flow: { id: 12, name: 'Summarize a text' }, desk: null },
            },
            {
                case: 'a recorded desk that now runs another flow',
                record: { flowId: 12, saveVersion: 3, deskId: 'd1' },
                flow: { name: 'Summarize a text', save_version: 3 },
                desks: [desk('d1', 30, 'Summarize a text')],
                expected: { kind: 'ready', flow: { id: 12, name: 'Summarize a text' }, desk: null },
            },
            {
                case: 'two desks running the flow: the recorded one',
                record: { flowId: 12, saveVersion: 3, deskId: 'd1' },
                flow: { name: 'Summarize a text', save_version: 3 },
                desks: [desk('d0', 12, 'Older desk'), desk('d1', 12, 'Summarize a text')],
                expected: {
                    kind: 'ready',
                    flow: { id: 12, name: 'Summarize a text' },
                    desk: { id: 'd1', name: 'Summarize a text' },
                },
            },
            {
                case: 'a flow saved again since',
                record: { flowId: 12, saveVersion: 3, deskId: 'd1' },
                flow: { name: 'Summarize a text', save_version: 4 },
                desks: [desk('d1', 12, 'Summarize a text')],
                expected: {
                    kind: 'changed',
                    flow: { id: 12, name: 'Summarize a text' },
                    desk: { id: 'd1', name: 'Summarize a text' },
                },
            },
            {
                case: 'a flow that is gone (deleted or in the recycle bin)',
                record: { flowId: 12, saveVersion: 3, deskId: 'd1' },
                flow: 'gone',
                desks: [desk('d1', 12, 'Summarize a text')],
                expected: { kind: 'none' },
            },
        ])('reads $case', async ({ record, flow, desks, expected }) => {
            remember(record);

            const state = firstValueFrom(service.loadState(SLUG));
            answer(flow, desks);

            expect(await state).toEqual(expected);
        });

        it('does not offer a record kept in another organization', async () => {
            remember({ flowId: 12, saveVersion: 3, deskId: 'd1' });
            TestBed.inject(ActiveOrgService).set(2);

            expect(await firstValueFrom(service.loadState(SLUG))).toEqual({ kind: 'none' });
        });
    });

    describe('tryExisting', () => {
        it('creates a desk for a flow that has none, records it, then opens a test chat on it', async () => {
            remember({ flowId: 12, saveVersion: 3, deskId: null });
            service
                .tryExisting(SLUG, { kind: 'ready', flow: { id: 12, name: 'Library summaries' }, desk: null })
                .subscribe();

            const deskCreate = http.expectOne({ method: 'POST', url: BINDINGS_URL });
            expect(deskCreate.request.body).toEqual({
                name: 'Library summaries',
                graph_id: 12,
                max_message_length: 50000,
            });
            deskCreate.flush(desk('d2', 12, 'Library summaries'));

            expect(remembered()).toEqual({ [SLUG]: { flowId: 12, saveVersion: 3, deskId: 'd2' } });
            await vi.waitFor(() => expect(router.url).toBe('/chat-bindings/d2'));
            expect(router.lastSuccessfulNavigation()?.extras.state).toEqual({ startTestChat: true });
        });

        it('opens a test chat on the desk the flow has, creating none and leaving the record as it was', async () => {
            // The desk was found by its flow (made since), not recorded.
            remember({ flowId: 12, saveVersion: 3, deskId: null });
            service
                .tryExisting(SLUG, {
                    kind: 'changed',
                    flow: { id: 12, name: 'Library summaries' },
                    desk: { id: 'd7', name: 'Library summaries' },
                })
                .subscribe();

            await vi.waitFor(() => expect(router.url).toBe('/chat-bindings/d7'));
            expect(router.lastSuccessfulNavigation()?.extras.state).toEqual({ startTestChat: true });
            http.expectNone({ method: 'POST', url: BINDINGS_URL });
            expect(remembered()).toEqual({ [SLUG]: { flowId: 12, saveVersion: 3, deskId: null } });
        });
    });
});
