import { humanizeErrorMessage } from './humanize-error-message.util';

describe('humanizeErrorMessage', () => {
    it.each([
        [
            'model: Changing where this sends its secrets requires the "Use" permission on Secrets.',
            'Model: Changing where this sends its secrets requires the "Use" permission on Secrets.',
        ],
        ['base_url: Ask an organization admin to grant it.', 'Base URL: Ask an organization admin to grant it.'],
        ['api_key_secret_id: The value was left unchanged.', 'API key secret: The value was left unchanged.'],
        ['secret_ids: Not allowed.', 'Secret ids: Not allowed.'],
        ['llm_config: Not found.', 'LLM config: Not found.'],
        ['id: Invalid.', 'ID: Invalid.'],
        [
            "allowed_source_cidrs: Not an IP address or CIDR range: 'abc'.",
            "Allowed senders: Not an IP address or CIDR range: 'abc'.",
        ],
        ["source_mode: 'nearby' is not a valid choice.", "Allowed senders: 'nearby' is not a valid choice."],
        ['auth_kind: Needs a public https address.', 'Auth strategy: Needs a public https address.'],
        [
            'webhook_trigger: allowed_source_cidrs: Not an IP address.',
            'Webhook trigger: Allowed senders: Not an IP address.',
        ],
        ['api_url_override: Invalid.', 'API URL override: Invalid.'],
        ['apikey_value: Kept as one word.', 'Apikey value: Kept as one word.'],
        ['constructor: Not an acronym.', 'Constructor: Not an acronym.'],
        ['python_code: secret_ids: Requires "Use".', 'Python code: Secret ids: Requires "Use".'],
        ['name: a tool with this name already exists.', 'Name: a tool with this name already exists.'],
        ['python_code.secret_ids: Requires "Use".', 'Python code: Secret ids: Requires "Use".'],
        [
            'ngrok_config.auth_token_secret_id: Changing the secrets requires "Use".',
            'Ngrok config: Auth token secret: Changing the secrets requires "Use".',
        ],
        [
            'classification_decision_table_node_list.3.prompt_configs.1.result_variable: Required.',
            'Classification decision table node list: Prompt configs: Result variable: Required.',
        ],
        ['model: Bad model.; base_url: Bad URL.', 'Model: Bad model.; Base URL: Bad URL.'],
        ['name: Taken.; python_code.secret_ids: Not allowed.', 'Name: Taken.; Python code: Secret ids: Not allowed.'],
        ['Read the docs at example.com: then retry.', 'Read the docs at example.com: then retry.'],
        ['quickstart will not attach a key: see the model.', 'Quickstart will not attach a key: see the model.'],
        ['the "Use" permission is missing.', 'The "Use" permission is missing.'],
        ['Already a sentence about base_url: kept.', 'Already a sentence about base_url: kept.'],
        ['Model: Already labelled.', 'Model: Already labelled.'],
        ['', ''],
        [null, ''],
        [undefined, ''],
    ])('%j -> %j', (message, expected) => {
        expect(humanizeErrorMessage(message)).toBe(expected);
    });
});
