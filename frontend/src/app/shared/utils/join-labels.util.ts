/** Labels joined as a sentence says them: "View", "List and View", "List, View and Edit". */
export function joinLabels(labels: readonly string[]): string {
    if (labels.length < 2) return labels.join('');
    return `${labels.slice(0, -1).join(', ')} and ${labels[labels.length - 1]}`;
}
