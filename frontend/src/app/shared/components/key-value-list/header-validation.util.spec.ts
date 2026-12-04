import { getHeaderRowError, getRowError } from './header-validation.util';

describe('getHeaderRowError', () => {
    it.each<[name: string, value: string, otherNames: string[], expected: string | null]>([
        ['', '', [], null],
        ['   ', '', [], null],
        ['', 'value', [], 'Header name is required'],
        ['X Team', 'v', [], "Header names can't contain spaces or special characters"],
        ['X:Team', 'v', [], "Header names can't contain spaces or special characters"],
        ['X-Team', '', [], 'Header value is required'],
        ['X-Team', '   ', [], 'Header value is required'],
        ['x-team', 'v', ['X-Team'], 'Duplicate header name'],
        ['X-Team', 'a\nb', [], "Header values can't contain line breaks"],
        ['X-Proxy_Key.1', 'v', [], null],
    ])('(%j, %j, %j) -> %j', (name, value, otherNames, expected) => {
        expect(getHeaderRowError(name, value, otherNames)).toBe(expected);
    });
});

describe('getRowError', () => {
    it.each<[name: string, value: string, otherNames: string[], expected: string | null]>([
        ['', '', [], null],
        ['', 'v', [], 'Name is required'],
        ['Very senior', 'v', [], null],
        ['eng', '', [], 'Value is required'],
        ['eng', 'v', ['eng'], 'Duplicate name'],
        ['eng', 'v', ['Eng'], null],
    ])('(%j, %j, %j) -> %j', (name, value, otherNames, expected) => {
        expect(getRowError(name, value, otherNames)).toBe(expected);
    });
});
