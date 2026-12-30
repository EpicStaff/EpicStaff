import { Injectable } from '@angular/core';

import { FILE_TYPES } from '../constants/constants';
import { DisplayedListDocument } from '../models/document.model';

@Injectable({
    providedIn: 'root',
})
export class FileListService {
    private readonly allowedTypes = FILE_TYPES;

    filterValidFiles(files: File[], maxFileBytes: number | null): File[] {
        return files.filter((file) => {
            const type = file.name.split('.').pop();
            const isAllowedType = !!type && this.allowedTypes.includes(type);
            const isAcceptableSize = maxFileBytes === null || file.size < maxFileBytes;
            // The server rejects the whole upload batch when any file in it is empty.
            const isNonEmpty = file.size > 0;
            return isAllowedType && isAcceptableSize && isNonEmpty;
        });
    }

    transformFilesToDisplayedDocuments(
        files: File[],
        collectionId: number,
        maxFileBytes: number | null
    ): DisplayedListDocument[] {
        return files.map((file: File) => {
            const type = file.name.split('.').pop();
            const isValidType = !!type && this.allowedTypes.includes(type);
            const isValidSize = maxFileBytes === null || file.size < maxFileBytes;
            const isNonEmpty = file.size > 0;

            return {
                file_name: file.name,
                file_size: file.size,
                source_collection: collectionId,
                isValidType,
                isValidSize,
                isNonEmpty,
            };
        });
    }

    filterDuplicatesByName(files: FileList, existingFiles: DisplayedListDocument[]): File[] {
        const arr: File[] = [];
        const existingNames = new Set(existingFiles.map((f) => f.file_name));

        for (const file of Array.from(files)) {
            if (existingNames.has(file.name)) continue;
            if (arr.some((f) => f.name === file.name)) continue;

            arr.push(file);
            existingNames.add(file.name);
        }
        return arr;
    }
}
