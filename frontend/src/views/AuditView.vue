<script setup lang="ts">
import { Search } from '@element-plus/icons-vue'
import { ElMessage } from 'element-plus'
import { onMounted, ref } from 'vue'

import { timeline } from '@/api/generated/endpoints/timeline/timeline'
import type { TimelineItem } from '@/api/generated/model'
import { problemMessage } from '@/api/http'
import { useAuthStore } from '@/stores/auth'
import { ACTION_TAG, AUDIT_ACTION_TAG, TARGET_TYPE_LABEL, fmtTime } from '@/utils/labels'

const auth = useAuthStore()
const items = ref<TimelineItem[]>([])
const next = ref<string | null>(null)
const loading = ref(false)
const q = ref('')
const types = ref<string[]>(['audit', 'change'])

async function load(reset: boolean) {
  loading.value = true
  try {
    const page = await timeline({
      limit: 40,
      before: reset ? undefined : (next.value ?? undefined),
      q: q.value || undefined,
      types: types.value.join(',') || undefined,
    })
    items.value = reset ? page.items : [...items.value, ...page.items]
    next.value = page.next
  } catch (err) {
    ElMessage.error(problemMessage(err))
  } finally {
    loading.value = false
  }
}
onMounted(() => load(true))

function tag(item: TimelineItem) {
  return (item.type === 'audit' ? AUDIT_ACTION_TAG : ACTION_TAG)[item.action] ?? 'info'
}
</script>

<template>
  <div class="page">
    <section class="card">
      <div class="card-head">
        <b>稽核時間軸</b>
        <span class="muted">誰在什麼時候改了什麼，和採集寫入的變更在同一條時間軸；稽核紀錄只能新增，資料庫不准修改或刪除</span>
      </div>
      <div class="filters">
        <el-checkbox-group v-model="types" @change="load(true)">
          <el-checkbox value="audit" :disabled="!auth.can('audit.view')">人的操作</el-checkbox>
          <el-checkbox value="change">採集與佈建變更</el-checkbox>
        </el-checkbox-group>
        <el-input v-model="q" placeholder="對象名稱" clearable style="width: 220px" size="small" :prefix-icon="Search" @change="load(true)" />
      </div>
      <el-timeline class="tl" data-testid="timeline">
        <el-timeline-item
          v-for="item in items"
          :key="`${item.type}-${item.id}`"
          :timestamp="fmtTime(item.at)"
          :type="tag(item) === 'danger' ? 'danger' : tag(item) === 'success' ? 'success' : 'primary'"
          placement="top"
        >
          <div class="row" :data-testid="`tl-${item.type}-${item.action}`">
            <el-tag size="small" :type="tag(item)">{{ item.action_label }}</el-tag>
            <span class="type">{{ TARGET_TYPE_LABEL[item.target_type] ?? item.target_type }}</span>
            <b>{{ item.target_name }}</b>
            <span class="muted">· {{ item.type === 'audit' ? item.actor_name : `採集：${item.actor_name}` }}</span>
            <span v-if="item.node_name" class="muted">· {{ item.node_name }}</span>
          </div>
          <ul v-if="item.changes.length" class="changes">
            <li v-for="c in item.changes" :key="c.field">
              {{ c.label }}：<span class="old">{{ c.old ?? '（空）' }}</span> → <span class="new">{{ c.new ?? '（空）' }}</span>
            </li>
          </ul>
        </el-timeline-item>
      </el-timeline>
      <div class="more">
        <el-button v-if="next" :loading="loading" @click="load(false)">載入更舊的</el-button>
        <span v-else-if="!loading" class="muted">沒有更舊的紀錄了</span>
      </div>
    </section>
  </div>
</template>

<style scoped>
.page {
  padding: 16px;
}
.card {
  background: #fff;
  border: 1px solid #e5e7eb;
  border-radius: 8px;
  padding: 12px 14px;
}
.card-head {
  display: flex;
  gap: 10px;
  align-items: baseline;
}
.filters {
  display: flex;
  gap: 16px;
  align-items: center;
  margin: 10px 0 14px;
}
.tl {
  padding-left: 4px;
}
.row {
  display: flex;
  gap: 6px;
  align-items: center;
  flex-wrap: wrap;
}
.type {
  color: #374151;
  font-size: 12px;
}
.changes {
  margin: 4px 0 0;
  padding-left: 18px;
  font-size: 12px;
  color: #374151;
}
.old {
  color: #9ca3af;
  text-decoration: line-through;
}
.new {
  color: #065f46;
}
.muted {
  color: #6b7280;
  font-size: 12px;
}
.more {
  text-align: center;
  padding: 8px;
}
</style>
