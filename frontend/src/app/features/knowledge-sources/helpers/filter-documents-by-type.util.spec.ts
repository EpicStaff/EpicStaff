import { DisplayedListDocument } from '../models/document.model';
import { filterDocumentsByType } from './filter-documents-by-type.util';

function document(overrides: Partial<DisplayedListDocument>): DisplayedListDocument {
    return {
        file_name: 'file',
        file_size: 1,
        source_collection: 1,
        isValidType: true,
        isValidSize: true,
        isNonEmpty: true,
        ...overrides,
    };
}

const PDF = document({ document_id: 1, file_name: 'a.pdf', file_type: 'pdf' });
const TXT = document({ document_id: 2, file_name: 'b.txt', file_type: 'txt' });
const UPLOADING = document({ file_name: 'd.txt' });
const REJECTED = document({ file_name: 'e.exe', isValidType: false });
const ALL = [PDF, TXT, UPLOADING, REJECTED];

describe('filterDocumentsByType', () => {
    it('keeps the stored documents of the chosen type, never hides uploads or rejected files, and keeps all for no type', () => {
        expect(filterDocumentsByType(ALL, 'pdf')).toEqual([PDF, UPLOADING, REJECTED]);
        expect(filterDocumentsByType(ALL, null)).toEqual(ALL);
    });
});
