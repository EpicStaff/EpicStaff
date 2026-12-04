import { ConditionGroup } from '../../../core/models/decision-table.model';
import {
    continueFlagAfterRouteCodeEdit,
    isRoutePortBlockedByContinue,
    normalizeRouteCode,
    routePortIdForRow,
} from './cdt-route-continue.util';

function row(overrides: Partial<ConditionGroup>): ConditionGroup {
    return {
        group_name: 'Condition 1',
        group_type: 'complex',
        expression: null,
        conditions: [],
        manipulation: null,
        next_node: null,
        ...overrides,
    };
}

describe('cdt-route-continue.util', () => {
    it.each<[string, ConditionGroup | undefined, string | null]>([
        ['a route code', row({ route_code: 'Needs Review' }), 'node1_decision-route-needs-review'],
        ['a route code with trailing space, as its own port', row({ route_code: 'A ' }), 'node1_decision-route-a-'],
        ['the same code without it', row({ route_code: 'A' }), 'node1_decision-route-a'],
        ['a whitespace-only code', row({ route_code: '   ' }), null],
        ['no code', row({ route_code: null }), null],
        ['no row', undefined, null],
    ])('gives %s the port id the canvas gives it', (_case, target, portId) => {
        expect(routePortIdForRow('node1', target)).toBe(portId);
    });

    it.each<{ case: string; rows: ConditionGroup[]; nodeId: string; portId: string; blocked: boolean }>([
        {
            case: 'the port of a row with Continue on',
            rows: [row({ route_code: 'approve', continue_flag: true })],
            nodeId: 'node1',
            portId: 'node1_decision-route-approve',
            blocked: true,
        },
        {
            case: 'a shared port when any owner has Continue on (legacy key)',
            rows: [
                row({ route_code: 'approve', continue_flag: false }),
                row({ route_code: 'approve', continue: true }),
            ],
            nodeId: 'node1',
            portId: 'node1_decision-route-approve',
            blocked: true,
        },
        {
            case: 'the port of a row with Continue off',
            rows: [row({ route_code: 'approve', continue_flag: false })],
            nodeId: 'node1',
            portId: 'node1_decision-route-approve',
            blocked: false,
        },
        {
            case: 'another route’s port',
            rows: [row({ route_code: 'reject', continue_flag: true }), row({ route_code: '', continue_flag: true })],
            nodeId: 'node1',
            portId: 'node1_decision-route-approve',
            blocked: false,
        },
        {
            case: 'the same port on another node',
            rows: [row({ route_code: 'approve', continue_flag: true })],
            nodeId: 'node2',
            portId: 'node1_decision-route-approve',
            blocked: false,
        },
        {
            case: 'the default port',
            rows: [row({ route_code: '', continue_flag: true })],
            nodeId: 'node1',
            portId: 'node1_decision-default',
            blocked: false,
        },
        {
            case: 'the own port of a saved code with trailing space',
            rows: [row({ route_code: 'approve ', continue_flag: true })],
            nodeId: 'node1',
            portId: 'node1_decision-route-approve-',
            blocked: true,
        },
        {
            case: 'the trimmed port next to a saved code with trailing space',
            rows: [row({ route_code: 'approve ', continue_flag: true })],
            nodeId: 'node1',
            portId: 'node1_decision-route-approve',
            blocked: false,
        },
    ])('canvas wiring of $case: blocked $blocked', ({ rows, nodeId, portId, blocked }) => {
        expect(isRoutePortBlockedByContinue(rows, nodeId, portId)).toBe(blocked);
    });

    it.each<[unknown, string]>([
        ['  approve \t', 'approve'],
        [' needs review ', 'needs review'],
        ['   ', ''],
        [null, ''],
        [42, ''],
    ])('normalizes route code %j to %j', (value, expected) => {
        expect(normalizeRouteCode(value)).toBe(expected);
    });

    it.each<[string | null | undefined, string | null | undefined, boolean | null]>([
        ['', 'approve', false],
        [null, 'approve', false],
        ['approve', 'reject', false],
        ['approve', '', true],
        ['approve', null, true],
        ['approve', '   ', true],
        ['', '  ', null],
        [undefined, '', null],
    ])('sets Continue after a route code edit from %j to %j: %j', (previous, next, flag) => {
        expect(continueFlagAfterRouteCodeEdit(previous, next)).toBe(flag);
    });
});
