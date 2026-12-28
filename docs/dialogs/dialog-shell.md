# Dialog shell

Every dialog in the frontend uses one frame: `app-dialog-shell` (`frontend/src/app/shared/components/dialog-shell/`). It draws the header, the ✕ button, the body, the footer and the size, and it handles closing. A dialog brings only its content and its buttons.

Don't build a dialog frame by hand: no own header, no own close button, no `keydownEvents` handler for Esc, no `disableClose` to stop a stray click.

## Sizes

| Size | When | Open with | Template |
|---|---|---|---|
| Small / medium | Confirmations and forms | `dialogShellConfig()` | `<app-dialog-shell>` |
| Large | Full-screen work: tables, editors, wizards | `largeDialogShellConfig()` | `<app-dialog-shell size="large">` |

- **Medium:** 560px wide. The height follows the content; a tall dialog stops 40px from the top and the bottom of the screen, and only its body scrolls. Buttons go in the footer, bottom right.
- **Large:** 40px from every edge of the screen, with a 40px side inset in the header and the body. There's no footer: the actions go in the header on the right.

```ts
this.dialog.open(CreateRoleDialogComponent, largeDialogShellConfig({ data }));
```

`largeDialogShellConfig()` doesn't accept `height` or `maxHeight`: the shell sets the large height itself, and a different pane height would cut the dialog.

## Header and buttons

- `dialogTitle` is required: 20/400, one line, ending with "…" and a tooltip when it's too long.
- `subtitle` adds a line under the title, for example a description or the organization's name.
- `icon` is for confirmations only.
- The main button is purple, or red for a destructive action. Cancel is a purple outline next to a purple button and a grey outline next to a red one.
- A large dialog with its own Cancel or Close sets `[showClose]="false"`. Medium dialogs keep ✕.

## Slots

Put an element into a slot with the attribute of the same name:

| Slot | Where | Example |
|---|---|---|
| `dialogTitleStart` / `dialogTitleEnd` | Next to the title | A Back arrow, a count |
| `dialogHeaderCenter` | Header, centred | A wizard stepper |
| `dialogHeaderActions` | Header, before ✕ | The actions of a large dialog |
| `dialogBodyHeader` | Above the body; stays put while the body scrolls | Tabs |
| `dialogFooterStart` | Footer, left | A secondary link |
| `dialogFooter` | Footer, right | Cancel first, the main button last |

An element inside `@if` or `@for` reaches its slot only when it's the block's one root element.

`bodyLayout="fill"` drops the body's padding and scroll, for content that lays out its own panes. Mark each of those panes `cdkScrollable` when it holds a picker, so an open list follows its field when the pane scrolls.

## Closing

✕, Esc and a click outside the dialog all go through the shell, in the same way:

1. `closeDisabled` true → nothing closes. Use it while the dialog saves.
2. `beforeClose` set → the shell asks it first. It answers `false` (stay open), `true` (close) or `{ result }` (close with that result), directly or as a Promise or Observable. A second ✕ or Esc while it's still answering doesn't ask again.
3. The dialog closes with `closeResult`, read at the moment it closes, or with the result `beforeClose` handed back.

`closeOnBackdrop` set to `false` makes the shell ignore clicks outside the dialog, while Esc and ✕ still close it. Use it for a form that a stray click mustn't lose.

Mark the footer's Cancel button `dialogFooter="cancel"`. Pressing it or ✕ then keeps the focus in the current field, so a validation error doesn't appear and move the button before the click lands. A dialog with `beforeClose` is left out, because some fields commit their value when they lose the focus.

A Cancel or Close button calls the shell's `close()`, so it goes the same way:

```html
<app-dialog-shell
    #shell
    size="large"
    dialogTitle="Create role"
    [showClose]="false"
    [closeOnBackdrop]="false"
    [closeDisabled]="isSaving()"
    [beforeClose]="confirmClose"
>
    <app-button dialogHeaderActions type="outline-primary" (click)="shell.close()">Cancel</app-button>
    <app-button dialogHeaderActions type="primary" (click)="save()">Save</app-button>
    …
</app-dialog-shell>
```

Bind `closeResult` only when the opener reads the result.

`isAskingBeforeClose` is a read-only signal: true while `beforeClose` is answering. Read it through the shell's reference when the dialog would otherwise close itself meanwhile; the create-folder dialog defers its own auto-close until the answer comes.

### Asking about unsaved changes

```ts
protected readonly confirmClose: DialogShellBeforeClose = () =>
    this.hasUnsavedChanges() ? this.confirmation.confirm({ … }) : true;
```

When the question itself decides the result (Save / Don't save / Cancel), hand it back instead of closing the dialog inside the guard:

```ts
map((answer) => (answer === 'save' ? { result: true } : answer === 'dont-save'))
```

### The one exception: `disableClose`

A dialog opened with `disableClose: true` closes itself. The shell then leaves Esc and the backdrop entirely to the dialog, and only its ✕ goes through the steps above. It's only for a dialog with its own Esc logic: the decision tree, where Esc first closes the search and the detail window, is the one dialog on the shell that uses it now. Don't use it to block a stray click (that's `closeOnBackdrop`) or to wait for a request (that's `closeDisabled`).

## Pickers inside a dialog

Dialogs are `aria-modal`, so a list that opens in a CDK overlay outside the dialog would be hidden from screen readers. The shared pickers link their list into the dialog's `aria-owns` while it's open. A new overlay opened from inside a dialog does the same with the `appLinkToModalDialog` directive, or `linkOverlayToModalDialog()` for an overlay created in code.

## Testing

Specs that render a dialog give it a fake `DialogRef` with `close`, `disableClose`, `keydownEvents` and `backdropClick`, because the shell listens to Esc and the backdrop. Use the shared fake from `frontend/src/app/shared/components/dialog-shell/testing/fake-dialog-ref.ts` (`createFakeDialogRef`, `pressEscape`, `clickBackdrop`, `closeResults`) instead of writing a new one.
