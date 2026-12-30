import { DisplayedListDocument } from '../models/document.model';

/** Whether a listed file passed client validation (type, size limit, not empty) and so is uploaded or stored. */
export function isValidListDocument(
    document: Pick<DisplayedListDocument, 'isValidType' | 'isValidSize' | 'isNonEmpty'>
): boolean {
    return document.isValidType && document.isValidSize && document.isNonEmpty;
}
