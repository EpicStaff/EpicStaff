import { NodeType } from '@shared/models';

import { KeyValueEntry, KeyValueMode } from '../models/key-value-node.model';
import { NodeModel } from '../models/node.model';
import { hasValidKeyValueEntries, invalidKeyValueNodeMessages, isStatePath, keyError } from './key-value-node.helpers';

// The tables below mirror the Django and crew parity tables: the panel and the flow save must accept
// exactly what the backend and crew accept.

describe('isStatePath', () => {
    it.each<[string, boolean]>([
        ['variables.a.b', true],
        ['variables.tags[0]', true],
        ['variables.tags[10]', true],
        ['variables.tags[0][1].name', true],
        ['variables.a_b.0', true],
        ['  variables.a  ', true],
        ['name', false],
        ['variables', false],
        ['variables.', false],
        [' variables. ', false],
        ['variables[', false],
        // Flow variables are a dict in crew, so an index straight after the root never resolves.
        ['variables[0]', false],
        ['variablesX.a', false],
        ['state.variables.a', false],
        ['variables.x|0', false],
        ['variables.user-name', false],
        ['variables.a b', false],
        ['variables.a.', false],
        ['variables.a..b', false],
        ['variables.a[x]', false],
        // An index is canonical, without leading zeros.
        ['variables.a[01]', false],
        ['variables.a[00]', false],
        ['variables.a[0][007]', false],
        ['variables.café', false],
        // Names starting with _ are private.
        ['variables._private', false],
        ['variables.user.__class__', false],
        ['variables.tags[0]._x', false],
        // DotDict method names, which crew can never read or write through.
        ['variables.items', false],
        ['variables.cart.keys', false],
        ['variables.tags[0].get', false],
        ['variables.a.model_dump', false],
        // Names that only contain a method name are fine.
        ['variables.items_count', true],
        ['variables.my_keys', true],
        ['variables.get_user', true],
        ['variables.a.Items', true],
    ])('%j is a state path: %s', (path, expected) => {
        expect(isStatePath(path)).toBe(expected);
    });
});

describe('keyError', () => {
    it.each<[string, ReturnType<typeof keyError>]>([
        ['k', null],
        ['_', null],
        ['_private', null],
        ['User_1', null],
        ['user_42', null],
        ['profile_{variables.user.id}', null],
        ['{variables.id}', null],
        ['{variables.id}_x', null],
        ['{variables.a}{variables.b}', null],
        ['p_{ variables.user.id }', null],
        ['a'.repeat(512), null],
        ['', 'required'],
        ['   ', 'required'],
        ['a'.repeat(513), 'maxlength'],
        ['1abc', 'keyTemplate'],
        ['4_user', 'keyTemplate'],
        ['9_{variables.id}', 'keyTemplate'],
        ['user-id', 'keyTemplate'],
        ['user id', 'keyTemplate'],
        ['user_4 2', 'keyTemplate'],
        ['user_-1', 'keyTemplate'],
        ['user_1.5', 'keyTemplate'],
        ['k ', 'keyTemplate'],
        [' k', 'keyTemplate'],
        ['k\n', 'keyTemplate'],
        ['user.name', 'keyTemplate'],
        ['naïve', 'keyTemplate'],
        ['user_é', 'keyTemplate'],
        ['a{b}', 'keyTemplate'],
        ['profile_{}', 'keyTemplate'],
        ['profile_{variables.x', 'keyTemplate'],
        ['{{variables.x}}', 'keyTemplate'],
        ['profile_{user.id}', 'keyTemplate'],
        ['profile_{variables._x}', 'keyTemplate'],
        ['profile_{variables.items}', 'keyTemplate'],
    ])('judges the key %j as %s', (key, expected) => {
        expect(keyError(key)).toBe(expected);
    });
});

describe('hasValidKeyValueEntries', () => {
    const keys = (count: number): KeyValueEntry[] =>
        Array.from({ length: count }, (_, index) => ({ key: `k${index}` }));

    it.each<[string, KeyValueMode, KeyValueEntry[], boolean]>([
        ['no entries', 'read', [], true],
        ['a delete key with a placeholder', 'delete', [{ key: 'profile_{variables.user.id}' }], true],
        ['a delete key with a placeholder that is not a state path', 'delete', [{ key: 'p_{user_id}' }], false],
        ['a delete key with spaces', 'delete', [{ key: 'user id' }], false],
        ['a delete key of only spaces', 'delete', [{ key: '  ' }], false],
        ['a delete key over the length limit', 'delete', [{ key: 'k'.repeat(513) }], false],
        ['a delete key through a DotDict method', 'delete', [{ key: 'p_{variables.cart.get}' }], false],
        ['repeated delete keys', 'delete', [{ key: 'a' }, { key: 'a' }], true],
        ['as many keys as the backend takes in one node', 'delete', keys(500), true],
        ['one key more than the backend takes', 'delete', keys(501), false],
        ['a write source with a default', 'write', [{ key: 'a', value: 'variables.a|0' }], true],
        ['a write source with an empty default', 'write', [{ key: 'a', value: 'variables.a|' }], true],
        ['a write source with a JSON default', 'write', [{ key: 'a', value: ' variables.a |{"x": 1}' }], true],
        ['a write default named like a method', 'write', [{ key: 'a', value: 'variables.a|items' }], true],
        ['a write source that is not a state path', 'write', [{ key: 'a', value: 'variables.a-b|0' }], false],
        ['a write default without a source', 'write', [{ key: 'a', value: '|0' }], false],
        ['a write source after its default', 'write', [{ key: 'a', value: 'a|variables.a' }], false],
        ['a write source through a DotDict method', 'write', [{ key: 'a', value: 'variables.cart.keys|0' }], false],
        // What a switch from delete leaves until the values are typed.
        [
            'a write value left at the prefill',
            'write',
            [{ key: 'profile_{variables.user.id}', value: 'variables.' }],
            false,
        ],
        ['an invalid write key', 'write', [{ key: 'user-id', value: 'variables.a' }], false],
        [
            'canonical indexes in a write key and source',
            'write',
            [{ key: 'p_{variables.a[10]}', value: 'variables.a[0]' }],
            true,
        ],
        [
            'two write rows with one key',
            'write',
            [
                { key: 'key2', value: 'variables.a' },
                { key: 'key2', value: 'variables.a' },
            ],
            false,
        ],
        [
            'write rows sharing a source',
            'write',
            [
                { key: 'a', value: 'variables.x' },
                { key: 'b', value: 'variables.x|0' },
            ],
            true,
        ],
        [
            'write rows with nested sources',
            'write',
            [
                { key: 'a', value: 'variables.user' },
                { key: 'b', value: 'variables.user.name' },
            ],
            true,
        ],
        ['a read target with a default', 'read', [{ key: 'a', value: 'variables.a|0' }], false],
        ['a private read target', 'read', [{ key: 'a', value: 'variables._a' }], false],
        ['a read target through a DotDict method', 'read', [{ key: 'a', value: 'variables.items' }], false],
        ['a read target with a non-canonical index', 'read', [{ key: 'a', value: 'variables.a[01]' }], false],
        [
            'read rows filling different variables',
            'read',
            [
                { key: 'a', value: 'variables.a' },
                { key: 'b', value: 'variables.b' },
            ],
            true,
        ],
        [
            'read rows sharing a key',
            'read',
            [
                { key: 'a', value: 'variables.x' },
                { key: 'a', value: 'variables.y' },
            ],
            true,
        ],
        [
            'read rows filling one variable, compared trimmed',
            'read',
            [
                { key: 'a', value: 'variables.x' },
                { key: 'b', value: ' variables.x ' },
            ],
            false,
        ],
        [
            'a read target inside another',
            'read',
            [
                { key: 'a', value: 'variables.user' },
                { key: 'b', value: 'variables.user.name' },
            ],
            false,
        ],
        [
            'a read target around another',
            'read',
            [
                { key: 'a', value: 'variables.user.name' },
                { key: 'b', value: 'variables.user' },
            ],
            false,
        ],
        [
            'a read target indexing another',
            'read',
            [
                { key: 'a', value: 'variables.user' },
                { key: 'b', value: 'variables.user[0]' },
            ],
            false,
        ],
        [
            'read targets whose names only start alike',
            'read',
            [
                { key: 'a', value: 'variables.user' },
                { key: 'b', value: 'variables.username' },
            ],
            true,
        ],
    ])('lets the flow save %s in %s mode: %s', (_case, mode, entries, expected) => {
        expect(hasValidKeyValueEntries({ key_value_table: 1, mode, entries })).toBe(expected);
    });
});

describe('invalidKeyValueNodeMessages', () => {
    it('names each key-value node the flow save must refuse, and no other node', () => {
        const keyValue = (node_name: string, nodeNumber: number, entries: KeyValueEntry[]): NodeModel =>
            ({
                type: NodeType.KEY_VALUE,
                node_name,
                nodeNumber,
                data: { key_value_table: 1, mode: 'write', entries },
            }) as unknown as NodeModel;
        const nodes: NodeModel[] = [
            keyValue('Unfinished', 1, [{ key: 'a', value: 'variables.a' }]),
            keyValue('Unfinished', 2, [{ key: 'a', value: 'variables.' }]),
            { type: NodeType.PYTHON, node_name: 'Code', data: {} } as unknown as NodeModel,
        ];

        // Same-named nodes are told apart by their number.
        expect(invalidKeyValueNodeMessages(nodes)).toEqual(['"Unfinished #2" has invalid keys or variable paths']);
    });
});
