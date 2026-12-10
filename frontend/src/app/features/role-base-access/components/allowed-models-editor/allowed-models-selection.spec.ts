import { ModelPolicyProvider } from '../../models/model-policy.model';
import { AllowedModelsSelection } from './allowed-models-selection';

const PROVIDERS: ModelPolicyProvider[] = [
    { provider: 'openai', label: 'OpenAI', models: ['gpt-large', 'gpt-small'] },
    { provider: 'anthropic', label: 'Anthropic', models: ['claude-large', 'claude-small', 'claude-tiny'] },
];

describe('AllowedModelsSelection', () => {
    it.each([
        { selected: ['gpt-large', 'gpt-small'], state: 'all' },
        { selected: ['gpt-large'], state: 'some' },
        { selected: [], state: 'none' },
    ])('a provider with $selected ticked is $state', ({ selected, state }) => {
        const selection = new AllowedModelsSelection(
            PROVIDERS,
            selected.map((model) => ({ provider: 'openai', model }))
        );

        expect(selection.providerState('openai')).toBe(state);
        expect(selection.providerCount('openai')).toBe(selected.length);
    });

    it('ticking a partly selected provider selects all its models', () => {
        const selection = new AllowedModelsSelection(PROVIDERS, [{ provider: 'anthropic', model: 'claude-small' }]);

        selection.toggleProvider('anthropic');

        expect(selection.toValue()).toEqual([
            { provider: 'anthropic', model: 'claude-large' },
            { provider: 'anthropic', model: 'claude-small' },
            { provider: 'anthropic', model: 'claude-tiny' },
        ]);
    });

    it('ticking a fully selected provider clears it and leaves the others', () => {
        const selection = new AllowedModelsSelection(PROVIDERS, [
            { provider: 'openai', model: 'gpt-large' },
            { provider: 'openai', model: 'gpt-small' },
            { provider: 'anthropic', model: 'claude-tiny' },
        ]);

        selection.toggleProvider('openai');

        expect(selection.toValue()).toEqual([{ provider: 'anthropic', model: 'claude-tiny' }]);
    });

    it('ticks and unticks one model', () => {
        const selection = new AllowedModelsSelection(PROVIDERS, []);

        selection.toggleModel('openai', 'gpt-small');
        expect(selection.isSelected('openai', 'gpt-small')).toBe(true);
        expect(selection.selectedCount).toBe(1);

        selection.toggleModel('openai', 'gpt-small');
        expect(selection.isSelected('openai', 'gpt-small')).toBe(false);
        expect(selection.selectedCount).toBe(0);
    });

    it('stores null while not restricted and an empty list when restricted with nothing ticked', () => {
        const unrestricted = new AllowedModelsSelection(PROVIDERS, null);
        expect(unrestricted.restricted).toBe(false);
        expect(unrestricted.toValue()).toBeNull();
        expect(unrestricted.total).toBe(5);

        const restricted = new AllowedModelsSelection(PROVIDERS, []);
        expect(restricted.restricted).toBe(true);
        expect(restricted.toValue()).toEqual([]);
    });

    it('drops a stored entry the providers do not offer', () => {
        const selection = new AllowedModelsSelection(PROVIDERS, [
            { provider: 'openai', model: 'gpt-retired' },
            { provider: 'gone', model: 'anything' },
            { provider: 'openai', model: 'gpt-large' },
        ]);

        expect(selection.toValue()).toEqual([{ provider: 'openai', model: 'gpt-large' }]);
        expect(selection.selectedCount).toBe(1);
    });

    it('ticks the given entries the providers offer, next to the ticks already there', () => {
        const selection = new AllowedModelsSelection(PROVIDERS, [{ provider: 'openai', model: 'gpt-large' }]);

        selection.selectEntries([
            { provider: 'anthropic', model: 'claude-tiny' },
            { provider: 'openai', model: 'gpt-retired' },
            { provider: 'gone', model: 'anything' },
        ]);

        expect(selection.toValue()).toEqual([
            { provider: 'openai', model: 'gpt-large' },
            { provider: 'anthropic', model: 'claude-tiny' },
        ]);
    });

    it('starts empty when restricted from all models, and keeps the ticks while restriction is off', () => {
        const selection = new AllowedModelsSelection(PROVIDERS, null);

        selection.setRestricted(true);
        expect(selection.toValue()).toEqual([]);

        selection.toggleModel('openai', 'gpt-large');
        selection.setRestricted(false);
        expect(selection.toValue()).toBeNull();

        selection.setRestricted(true);
        expect(selection.toValue()).toEqual([{ provider: 'openai', model: 'gpt-large' }]);
    });
});
