import { humanizeErrorMessage } from './humanize-error-message.util';

describe('humanizeErrorMessage', () => {
    it.each([
        ['base_url: Ask an organization admin to grant it.', 'Base URL: Ask an organization admin to grant it.'],
        ['api_key_secret_id: The value was left unchanged.', 'API key secret: The value was left unchanged.'],
        ['apikey_value: Kept as one word.', 'Apikey value: Kept as one word.'],
        ["source_mode: 'nearby' is not a valid choice.", "Allowed senders: 'nearby' is not a valid choice."],
        ['python_code: secret_ids: Requires "Use".', 'Python code: Secret ids: Requires "Use".'],
        ['model: Bad model.; base_url: Bad URL.', 'Model: Bad model.; Base URL: Bad URL.'],
        ['the "Use" permission is missing.', 'The "Use" permission is missing.'],
        ['Already a sentence about base_url: kept.', 'Already a sentence about base_url: kept.'],
        ['Model: Already labelled.', 'Model: Already labelled.'],
        [null, ''],
        [undefined, ''],
    ])('%j -> %j', (message, expected) => {
        expect(humanizeErrorMessage(message)).toBe(expected);
    });
});
