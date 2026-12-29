# Most Label entries one file may carry. Each is a small row but costs several queries, and
# the file they come in may be a tools import of any size. An organization labels its items
# with tens of labels, so this leaves real exports far below it.
MAX_IMPORTED_LABELS = 1000
