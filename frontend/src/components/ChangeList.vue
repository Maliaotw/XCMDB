<script setup lang="ts">
import type { ChangeRecord } from '@/api/generated/model'
import { ACTION_TAG, KIND_LABEL, fmtTime } from '@/utils/labels'

defineProps<{ rows: readonly ChangeRecord[]; showSource?: boolean }>()
const emit = defineEmits<{ (e: 'open-resource', id: number): void }>()
</script>

<template>
  <el-timeline class="changes" data-testid="change-list">
    <el-timeline-item
      v-for="c in rows"
      :key="c.id"
      :timestamp="fmtTime(c.created_at)"
      placement="top"
      :type="ACTION_TAG[c.action]"
      hollow
    >
      <div class="head">
        <el-tag class="action" size="small" :type="ACTION_TAG[c.action]" effect="light" disable-transitions>{{ c.action_label }}</el-tag>
        <span class="muted">{{ KIND_LABEL[c.resource_kind] ?? c.resource_kind }}</span>
        <el-link v-if="c.resource" type="primary" :underline="false" @click="emit('open-resource', c.resource)">{{ c.resource_name }}</el-link>
        <b v-else>{{ c.resource_name }}</b>
        <span v-if="showSource && c.source_name" class="muted">· {{ c.source_name }}</span>
      </div>
      <ul v-if="c.changes.length" class="diff">
        <li v-for="f in c.changes" :key="f.field">
          <span class="label">{{ f.label }}</span>
          <template v-if="f.old !== null || c.action === 'updated'">
            <span class="old">{{ f.old ?? '（空）' }}</span>
            <span class="arrow">→</span>
          </template>
          <span class="new">{{ f.new ?? '（空）' }}</span>
          <span v-if="f.reason" class="reason">（{{ f.reason }}）</span>
        </li>
      </ul>
    </el-timeline-item>
    <el-empty v-if="!rows.length" description="沒有變更紀錄" :image-size="80" />
  </el-timeline>
</template>

<style scoped>
.changes {
  padding: 4px 0 0 2px;
}
.action {
  flex-shrink: 0;
  min-width: 44px;
  justify-content: center;
}
.head {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.diff {
  margin: 6px 0 0;
  padding-left: 18px;
  font-size: 13px;
  color: #374151;
}
.diff li {
  margin: 2px 0;
}
.label {
  color: #6b7280;
  margin-right: 6px;
}
.old {
  text-decoration: line-through;
  color: #9ca3af;
  font-family: var(--el-font-family-mono, monospace);
}
.new {
  color: #065f46;
  font-family: var(--el-font-family-mono, monospace);
}
.arrow {
  margin: 0 6px;
  color: #9ca3af;
}
.reason {
  color: #6b7280;
}
.muted {
  color: #6b7280;
  font-size: 12px;
}
</style>
