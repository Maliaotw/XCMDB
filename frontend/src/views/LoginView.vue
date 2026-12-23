<script setup lang="ts">
import { ElMessage } from 'element-plus'
import { reactive, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import { problemMessage } from '@/api/http'
import { useAuthStore } from '@/stores/auth'

const auth = useAuthStore()
const router = useRouter()
const route = useRoute()

const form = reactive({ username: '', password: '' })
const loading = ref(false)

// Local demo only: the seeded accounts share DEMO_PASSWORD (see backend/.env.example).
const demoPassword = import.meta.env.VITE_DEMO_PASSWORD as string | undefined
// The public demo (deploy/demo): say what is simulated and that the data resets.
const publicDemo = import.meta.env.VITE_PUBLIC_DEMO === 'true'
const demoAccounts = [
  { username: 'admin', label: '管理員', hint: '全公司，含未歸屬' },
  { username: 'ops', label: '維運（支付）', hint: '只看得到支付業務線' },
  { username: 'viewer', label: '唯讀稽核', hint: '全公司唯讀' },
]

async function submit(username = form.username, password = form.password) {
  if (!username || !password) {
    ElMessage.warning('請輸入帳號和密碼')
    return
  }
  loading.value = true
  try {
    await auth.login(username, password)
    const next = typeof route.query.next === 'string' && route.query.next.startsWith('/') ? route.query.next : '/'
    router.replace(next)
  } catch (err) {
    ElMessage.error(problemMessage(err, '登入失敗'))
  } finally {
    loading.value = false
  }
}
</script>

<template>
  <div class="login">
    <el-card class="card" shadow="never">
      <h1>XCMDB</h1>
      <p class="muted">青石網路（虛構）· 機房資產、虛擬機與雲資源</p>
      <el-alert v-if="publicDemo" type="info" :closable="false" class="notice" data-testid="public-demo-notice">
        公開 demo：vCenter、iDRAC、AWS、阿里雲和主機都是模擬器，CMDB 本身的功能是真的。資料每天自動重置。
        <a href="https://github.com/Maliaotw/XCMDB/tree/v2" target="_blank" rel="noopener">原始碼</a>
      </el-alert>
      <el-form label-position="top" @submit.prevent="submit()">
        <el-form-item label="帳號">
          <el-input v-model="form.username" autocomplete="username" data-testid="username" />
        </el-form-item>
        <el-form-item label="密碼">
          <el-input v-model="form.password" type="password" show-password autocomplete="current-password" data-testid="password" />
        </el-form-item>
        <el-button type="primary" native-type="submit" :loading="loading" class="full" data-testid="login">登入</el-button>
      </el-form>
      <template v-if="demoPassword">
        <el-divider>以示範角色試用</el-divider>
        <div class="demo">
          <el-button
            v-for="d in demoAccounts"
            :key="d.username"
            :data-testid="`demo-${d.username}`"
            :disabled="loading"
            @click="submit(d.username, demoPassword)"
          >
            <div class="demo-label">{{ d.label }}</div>
          </el-button>
        </div>
        <ul class="hints muted">
          <li v-for="d in demoAccounts" :key="d.username"><b>{{ d.label }}</b>：{{ d.hint }}</li>
        </ul>
      </template>
    </el-card>
  </div>
</template>

<style scoped>
.notice {
  margin-bottom: 16px;
}
.login {
  min-height: 100%;
  display: grid;
  place-items: center;
  background: linear-gradient(135deg, #1f2a37, #2f6fed);
}
.card {
  width: 400px;
  border-radius: 12px;
}
h1 {
  margin: 0 0 4px;
}
.full {
  width: 100%;
}
.demo {
  display: flex;
  gap: 8px;
}
.demo .el-button {
  flex: 1;
  margin: 0;
}
.hints {
  font-size: 12px;
  padding-left: 18px;
  margin: 12px 0 0;
  line-height: 1.8;
}
</style>
