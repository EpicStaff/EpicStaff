import { HttpErrorResponse } from '@angular/common/http';

import { RECYCLE_BIN_TAB_BY_KEY } from '../constants/recycle-bin-tabs.constants';
import { RecycleBinItem } from '../models/recycle-bin.model';
import {
    bulkActionErrorMessage,
    emptyRecycleBinConfirmationDialog,
    purgeConfirmationMessage,
    purgeSelectedConfirmationDialog,
} from './recycle-bin-messages.util';

function binItem(name: string): RecycleBinItem {
    return {
        key: 'flow-1',
        id: 1,
        source: 'flow',
        name,
        displayName: name,
        kind: '',
        deletedAt: new Date(),
        daysLeft: 3,
        details: [],
        contents: [],
        contentsTotal: 0,
        hiddenContentsCount: 0,
    };
}

describe('recycle bin messages', () => {
    it('escapes item names in the HTML message and asks for a typed phrase only to empty the whole bin', () => {
        expect(purgeConfirmationMessage(binItem('<img src=x>'))).toContain('<strong>&lt;img src=x&gt;</strong>');
        const selected = purgeSelectedConfirmationDialog(['a', '<c>']);
        expect(selected.message).toContain('<strong>&lt;c&gt;</strong>');
        expect(selected.verification).toBeUndefined();
        expect(emptyRecycleBinConfirmationDialog([RECYCLE_BIN_TAB_BY_KEY.flows]).verification).toEqual({
            phrase: 'empty-recycle-bin',
        });
    });

    it('leaves a 403 on a bulk action to the forbidden interceptor, but explains other errors', () => {
        expect(bulkActionErrorMessage(new HttpErrorResponse({ status: 403 }), 'restore')).toBeNull();
        expect(bulkActionErrorMessage(new HttpErrorResponse({ status: 500 }), 'restore')).not.toBeNull();
    });
});
