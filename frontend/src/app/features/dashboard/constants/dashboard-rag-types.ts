import { DashboardKnowledgeUsage } from '../models/dashboard-report.model';

export const DASHBOARD_RAG_TYPES: Record<DashboardKnowledgeUsage['rag_type'], { icon: string; label: string }> = {
    naive: { icon: 'ti-file-text', label: 'Naive RAG' },
    graph: { icon: 'ti-chart-dots-3', label: 'GraphRAG' },
};

export function knowledgeTokens(usage: DashboardKnowledgeUsage): number {
    return usage.embedding_tokens + usage.llm_input_tokens + usage.llm_output_tokens;
}
