import { Signal } from '@angular/core';

/** The items of one type in the role editor (the item list, the file tree), as "Reset all" in their row for future
 *  items drives them. */
export interface ResettableRoleItems {
    /** Nothing to reset. */
    readonly resetAllDisabled: Signal<boolean>;
    /** Sets every item back: a flat item to the future permissions, a file or folder to what it inherits. */
    resetAll(): void;
}
