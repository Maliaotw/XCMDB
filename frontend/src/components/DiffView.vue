<script setup lang="ts">
import { computed } from 'vue'

/** A unified diff, line by line, coloured like a code review. */
const props = defineProps<{ diff: string }>()
const lines = computed(() =>
  props.diff
    .replace(/\n$/, '')
    .split('\n')
    .map((text) => ({
      text,
      kind: text.startsWith('+++') || text.startsWith('---') ? 'file' : text.startsWith('@@') ? 'hunk' : text.startsWith('+') ? 'add' : text.startsWith('-') ? 'del' : 'ctx',
    })),
)
</script>

<template>
  <pre class="diff" data-testid="diff"><span v-for="(l, i) in lines" :key="i" :class="l.kind">{{ l.text }}
</span></pre>
</template>

<style scoped>
.diff {
  margin: 0;
  background: #0f172a;
  color: #cbd5e1;
  padding: 8px 10px;
  border-radius: 6px;
  font-size: 12px;
  line-height: 1.5;
  overflow: auto;
  max-height: 360px;
}
.add {
  color: #86efac;
}
.del {
  color: #fca5a5;
}
.hunk {
  color: #7dd3fc;
}
.file {
  color: #94a3b8;
}
</style>
