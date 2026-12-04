import { storageFormatGroup } from './recycle-bin-contents.util';

describe('storageFormatGroup', () => {
    it.each([
        ['report.pdf', 'file', 'PDF'],
        ['sub/notes.md', 'file', 'MD'],
        ['data.backup.json', 'file', 'JSON'],
        ['Makefile', 'file', 'No extension'],
        ['.env', 'file', 'No extension'],
        ['notes.', 'file', 'No extension'],
        ['sub/', 'folder', 'Folder'],
    ])('puts %s (%s) in %s', (name, nodeType, group) => {
        expect(storageFormatGroup({ name, nodeType })).toBe(group);
    });
});
