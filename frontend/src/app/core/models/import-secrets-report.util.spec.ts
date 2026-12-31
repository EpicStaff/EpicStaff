import { ENTITY_TYPE_LABELS } from '@shared/constants';
import { FLOW_NODE_TYPE_LABELS, NodeType } from '@shared/models';

import { MissingImportSecret, MissingImportSecretReason } from './import-result.model';
import {
    describeMissingSecret,
    importSecretsEntry,
    importSecretsReport,
    importSecretsWarning,
} from './import-secrets-report.util';

const SLACK_TOKEN_NOT_FOUND: MissingImportSecret = {
    entity_type: 'PythonNode',
    name: 'Fetch',
    field: 'python_code',
    secret_name: 'SLACK_TOKEN',
    reason: 'not_found',
};

const OPENAI_KEY_CREATED = { id: 11, name: 'OPENAI_KEY' };
const GITHUB_TOKEN_REUSED = { id: 5, name: 'GITHUB_TOKEN' };

/** The `Secret` entry of an import summary: the placeholders the import created and the live secrets it bound. */
function secretEntry(created: { id: number; name: string }[], reused: { id: number; name: string }[] = []) {
    return {
        total: created.length + reused.length,
        created: { count: created.length, items: created },
        reused: { count: reused.length, items: reused },
    };
}

describe('importSecretsEntry', () => {
    it("reads the Secret entry at the top level of an import's result", () => {
        const entry = secretEntry([OPENAI_KEY_CREATED], [GITHUB_TOKEN_REUSED]);

        expect(importSecretsEntry({ Flow: { total: 1 }, Secret: entry, missing_secrets: [] })).toEqual(entry);
    });

    it("reads the Secret entry inside a node paste's summary", () => {
        const entry = secretEntry([], [GITHUB_TOKEN_REUSED]);

        expect(importSecretsEntry({ content: {}, summary: { Secret: entry }, missing_secrets: [] })).toEqual(entry);
    });

    it.each([
        { result: 'an import that bound no secret', value: { Flow: { total: 1 }, missing_secrets: [] } },
        { result: 'a node paste that bound no secret', value: { content: {}, summary: {}, missing_secrets: [] } },
        { result: 'a result that is not an object', value: 'import job' },
    ])('is undefined for $result', ({ value }) => {
        expect(importSecretsEntry(value)).toBeUndefined();
    });
});

describe('importSecretsReport', () => {
    it.each([
        { result: 'null', value: null },
        { result: 'a string', value: 'imported' },
        { result: 'an object without secrets', value: { Flow: { total: 1 } } },
        { result: 'a missing list that is not an array', value: { missing_secrets: {} } },
    ])('reports nothing for $result', ({ value }) => {
        expect(importSecretsReport(value)).toEqual({ created: [], missing: [] });
    });

    it("reads the created placeholders from an import result's Secret entry, and its missing list", () => {
        const report = importSecretsReport({
            Secret: secretEntry([OPENAI_KEY_CREATED], [GITHUB_TOKEN_REUSED]),
            missing_secrets: [SLACK_TOKEN_NOT_FOUND],
        });

        // A reused secret already had its value: it is not reported.
        expect(report).toEqual({ created: [OPENAI_KEY_CREATED], missing: [SLACK_TOKEN_NOT_FOUND] });
    });

    it("reads the created placeholders from the Secret entry inside a node paste's summary", () => {
        const report = importSecretsReport({
            content: {},
            summary: { Secret: secretEntry([OPENAI_KEY_CREATED], [GITHUB_TOKEN_REUSED]) },
            missing_secrets: [SLACK_TOKEN_NOT_FOUND],
        });

        expect(report).toEqual({ created: [OPENAI_KEY_CREATED], missing: [SLACK_TOKEN_NOT_FOUND] });
    });

    it('reports nothing for an import that only reused secrets', () => {
        expect(importSecretsReport({ Secret: secretEntry([], [GITHUB_TOKEN_REUSED]), missing_secrets: [] })).toEqual({
            created: [],
            missing: [],
        });
    });
});

describe('describeMissingSecret', () => {
    it.each([
        {
            owner: 'a named Python node',
            entry: SLACK_TOKEN_NOT_FOUND,
            expected: 'Fetch — SLACK_TOKEN: no secret with this name',
        },
        // The file is untrusted: a missing or empty owner name falls back to the owner type's label.
        {
            owner: 'a Python node with an empty name',
            entry: { ...SLACK_TOKEN_NOT_FOUND, name: '' },
            expected: `${FLOW_NODE_TYPE_LABELS[NodeType.PYTHON]} — SLACK_TOKEN: no secret with this name`,
        },
        {
            owner: 'a webhook trigger node without a name',
            entry: {
                ...SLACK_TOKEN_NOT_FOUND,
                entity_type: 'WebhookTriggerNode',
                name: null,
                reason: 'not_referenceable' as const,
            },
            expected: `${FLOW_NODE_TYPE_LABELS[NodeType.WEBHOOK_TRIGGER]} — SLACK_TOKEN: this credential may not use it`,
        },
        {
            owner: 'a Python tool without a name',
            entry: { ...SLACK_TOKEN_NOT_FOUND, entity_type: 'PythonCodeTool', name: null },
            expected: `${ENTITY_TYPE_LABELS['PythonCodeTool']} — SLACK_TOKEN: no secret with this name`,
        },
        // A Classification Decision Table reads secrets from two code fields: each entry says which one.
        {
            owner: "a Classification Decision Table's pre-computation code",
            entry: {
                entity_type: 'ClassificationDecisionTableNode',
                name: 'Route',
                field: 'pre_python_code',
                secret_name: 'OLD_KEY',
                reason: 'not_found' as const,
            },
            expected: 'Route (pre-computation code) — OLD_KEY: no secret with this name',
        },
        {
            owner: "a Classification Decision Table's post-computation code",
            entry: {
                entity_type: 'ClassificationDecisionTableNode',
                name: 'Route',
                field: 'post_python_code',
                secret_name: 'BAD"NAME',
                reason: 'invalid_name' as const,
            },
            expected: 'Route (post-computation code) — BAD"NAME: the name is not allowed',
        },
        {
            owner: 'a webhook trigger whose existing secret cannot authenticate it',
            entry: {
                entity_type: 'WebhookTrigger',
                name: 'orders',
                field: 'auth_secret',
                secret_name: 'SHORT_KEY',
                reason: 'unsuitable_value' as const,
            },
            expected: 'orders — SHORT_KEY: its value cannot be used for this webhook trigger',
        },
        // A newer server may send a reason this frontend does not know yet.
        {
            owner: 'an unknown reason',
            entry: { ...SLACK_TOKEN_NOT_FOUND, reason: 'quarantined' as MissingImportSecretReason },
            expected: 'Fetch — SLACK_TOKEN: not bound',
        },
    ])('names the owner, the secret and the reason for $owner', ({ entry, expected }) => {
        expect(describeMissingSecret(entry)).toBe(expected);
    });
});

describe('importSecretsWarning', () => {
    const ENTER_VALUES_YOURSELF = 'Enter the real values in Settings → Secrets.';
    const ASK_SOMEONE_ELSE = 'Ask someone who can update secrets to enter the real values.';

    it('is null when the import created and left out no secrets', () => {
        expect(importSecretsWarning({ created: [], missing: [] }, true)).toBeNull();
    });

    it.each([
        { canEnterValues: true, followUp: ENTER_VALUES_YOURSELF, otherFollowUp: ASK_SOMEONE_ELSE },
        { canEnterValues: false, followUp: ASK_SOMEONE_ELSE, otherFollowUp: ENTER_VALUES_YOURSELF },
    ])(
        'names the created secrets with the follow-up for a user who can enter values: $canEnterValues',
        ({ canEnterValues, followUp, otherFollowUp }) => {
            const warning = importSecretsWarning(
                { created: [OPENAI_KEY_CREATED, { id: 12, name: 'SLACK_TOKEN' }], missing: [] },
                canEnterValues
            )!;

            expect(warning).toContain('OPENAI_KEY, SLACK_TOKEN');
            expect(warning).toContain(followUp);
            expect(warning).not.toContain(otherFollowUp);
        }
    );

    it('lists only the unbound secrets when nothing was created', () => {
        const warning = importSecretsWarning({ created: [], missing: [SLACK_TOKEN_NOT_FOUND] }, true)!;

        expect(warning).toContain('Fetch — SLACK_TOKEN: no secret with this name');
        expect(warning).not.toContain(ENTER_VALUES_YOURSELF);
    });

    it('tells both the created and the unbound secrets', () => {
        const warning = importSecretsWarning(
            { created: [OPENAI_KEY_CREATED], missing: [SLACK_TOKEN_NOT_FOUND] },
            false
        )!;

        expect(warning).toContain('OPENAI_KEY');
        expect(warning).toContain(ASK_SOMEONE_ELSE);
        expect(warning).toContain('Fetch — SLACK_TOKEN: no secret with this name');
    });
});
