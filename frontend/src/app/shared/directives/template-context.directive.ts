import { Directive, input } from '@angular/core';

/**
 * Types the `let-` variables of an `<ng-template>`, which the template type checker reads as `any` otherwise. Bind a
 * value of the context's type; only its type is used:
 * `<ng-template #row [appTemplateContext]="rowContext" let-item>` with
 * `protected readonly rowContext = {} as RowContext;`.
 */
@Directive({ selector: 'ng-template[appTemplateContext]' })
export class TemplateContextDirective<Context> {
    readonly appTemplateContext = input.required<Context>();

    // Read by the template type checker only, which passes both arguments; never called at run time.
    /* eslint-disable @typescript-eslint/no-unused-vars */
    static ngTemplateContextGuard<Context>(
        directive: TemplateContextDirective<Context>,
        context: unknown
    ): context is Context {
        return true;
    }
    /* eslint-enable @typescript-eslint/no-unused-vars */
}
