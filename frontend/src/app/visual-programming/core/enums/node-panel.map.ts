import { Type } from '@angular/core';
import { NodeType } from '@shared/models';

import { AgentNodePanelComponent } from '../../components/node-panels/agent-node-panel/agent-node-panel.component';
import { AudioToTextNodePanelComponent } from '../../components/node-panels/audio-to-text-node-panel/audio-to-text-node-panel.component';
import { ClassificationDecisionTableNodePanelComponent } from '../../components/node-panels/classification-decision-table-node-panel/classification-decision-table-node-panel.component';
import { DecisionTableNodePanelComponent } from '../../components/node-panels/decision-table-node-panel/decision-table-node-panel.component';
import { EndNodePanelComponent } from '../../components/node-panels/end-node-panel/end-node-panel.component';
import { FileExtractorNodePanelComponent } from '../../components/node-panels/file-extractor-node-panel/file-extractor-node-panel.component';
import { HumanApprovalNodePanelComponent } from '../../components/node-panels/human-approval-node-panel/human-approval-node-panel.component';
import { KeyValueNodePanelComponent } from '../../components/node-panels/key-value-node-panel/key-value-node-panel.component';
import { KnowledgeRetrieverNodePanelComponent } from '../../components/node-panels/knowledge-retriever-node-panel/knowledge-retriever-node-panel.component';
import { PythonNodePanelComponent } from '../../components/node-panels/python-node-panel/python-node-panel.component';
import { ScheduleTriggerNodePanelComponent } from '../../components/node-panels/schedule-trigger-node-panel/schedule-trigger-node-panel.component';
import { SubGraphNodePanelComponent } from '../../components/node-panels/subgraph-node-panel/subgraph-node-panel.component';
import { TaskNodePanelComponent } from '../../components/node-panels/task-node-panel/task-node-panel.component';
import { TelegramTriggerNodePanelComponent } from '../../components/node-panels/telegram-trigger-node-panel/telegram-trigger-node-panel.component';
import { WebhookTriggerNodePanelComponent } from '../../components/node-panels/webhook-trigger-node-panel/webhook-trigger-node-panel.component';
import { NodeModel } from '../models/node.model';
import { NodePanel } from '../models/node-panel.interface';

const asNodePanelComponent = <T extends NodeModel>(component: Type<NodePanel<T>>): Type<NodePanel<NodeModel>> =>
    component as unknown as Type<NodePanel<NodeModel>>;

export const PANEL_COMPONENT_MAP: Record<string, Type<NodePanel<NodeModel>>> = {
    python: asNodePanelComponent(PythonNodePanelComponent),
    'file-extractor': asNodePanelComponent(FileExtractorNodePanelComponent),
    'webhook-trigger': asNodePanelComponent(WebhookTriggerNodePanelComponent),
    'telegram-trigger': asNodePanelComponent(TelegramTriggerNodePanelComponent),
    end: asNodePanelComponent(EndNodePanelComponent),
    subgraph: asNodePanelComponent(SubGraphNodePanelComponent),
    table: asNodePanelComponent(DecisionTableNodePanelComponent),
    'classification-decision-table': asNodePanelComponent(ClassificationDecisionTableNodePanelComponent),
    [NodeType.AUDIO_TO_TEXT]: asNodePanelComponent(AudioToTextNodePanelComponent),
    [NodeType.SCHEDULE_TRIGGER]: asNodePanelComponent(ScheduleTriggerNodePanelComponent),
    [NodeType.TASK]: asNodePanelComponent(TaskNodePanelComponent),
    [NodeType.AGENT]: asNodePanelComponent(AgentNodePanelComponent),
    [NodeType.KNOWLEDGE_RETRIEVER]: asNodePanelComponent(KnowledgeRetrieverNodePanelComponent),
    [NodeType.KEY_VALUE]: asNodePanelComponent(KeyValueNodePanelComponent),
    [NodeType.HUMAN_APPROVAL]: asNodePanelComponent(HumanApprovalNodePanelComponent),
};

/** Panels whose header content is a 28px row, leaving the most height to their grid. */
export const COMPACT_HEADER_NODE_TYPES: ReadonlySet<string> = new Set([NodeType.TABLE, NodeType.CLASSIFICATION_TABLE]);

/** Panels with no expand button: the tables always open expanded, the others are too small to need it. */
export const NO_EXPAND_BUTTON_NODE_TYPES: ReadonlySet<string> = new Set([
    NodeType.TABLE,
    NodeType.CLASSIFICATION_TABLE,
    NodeType.SCHEDULE_TRIGGER,
    NodeType.KEY_VALUE,
    NodeType.HUMAN_APPROVAL,
]);
