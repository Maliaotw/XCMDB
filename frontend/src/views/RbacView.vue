<script setup lang="ts">
import { Delete, Plus } from '@element-plus/icons-vue'
import { useQueryClient } from '@tanstack/vue-query'
import { ElMessage, ElMessageBox } from 'element-plus'
import { computed, reactive, ref } from 'vue'

import { usePermissionsList } from '@/api/generated/endpoints/permissions/permissions'
import { roleBindingsCreate, roleBindingsDestroy, useRoleBindingsList } from '@/api/generated/endpoints/role-bindings/role-bindings'
import { rolesCreate, rolesDestroy, rolesPartialUpdate, useRolesList } from '@/api/generated/endpoints/roles/roles'
import { useUsersList, useUsersPermissions } from '@/api/generated/endpoints/users/users'
import type { Role } from '@/api/generated/model'
import { problemMessage } from '@/api/http'
import { useBusinessTree } from '@/composables/useBusinessTree'
import { useAuthStore } from '@/stores/auth'
import { fmtTime } from '@/utils/labels'

const auth = useAuthStore()
const tree = useBusinessTree()
const qc = useQueryClient()
const tab = ref<'roles' | 'bindings' | 'effective'>('roles')

const perms = usePermissionsList()
const roles = useRolesList()
const users = useUsersList()
const canEditRoles = computed(() => auth.canEverywhere('rbac.change'))
const canBind = computed(() => auth.can('rbac.change'))

const permGroups = computed(() => {
  const out = new Map<string, { code: string; name: string }[]>()
  for (const p of perms.data.value ?? []) {
    if (!out.has(p.group)) out.set(p.group, [])
    out.get(p.group)!.push(p)
  }
  return [...out.entries()]
})
const permName = computed(() => new Map((perms.data.value ?? []).map((p) => [p.code, p.name])))

async function refresh() {
  await qc.invalidateQueries({ queryKey: ['api', 'v1', 'roles'] })
  await qc.invalidateQueries({ queryKey: ['api', 'v1', 'role-bindings'] })
  await qc.invalidateQueries({ queryKey: ['api', 'v1', 'users'] })
}

// ------------------------------------------------------------------ 角色
const roleOpen = ref(false)
const editingRole = ref<Role | null>(null)
const roleForm = reactive({ code: '', name: '', description: '', permissions: [] as string[] })
function openRole(role: Role | null) {
  editingRole.value = role
  Object.assign(roleForm, role ? { code: role.code, name: role.name, description: role.description ?? '', permissions: [...role.permissions] } : { code: '', name: '', description: '', permissions: [] })
  roleOpen.value = true
}
async function saveRole() {
  try {
    if (editingRole.value) {
      await rolesPartialUpdate(editingRole.value.id, { name: roleForm.name, description: roleForm.description, permissions: roleForm.permissions })
    } else {
      await rolesCreate({ ...roleForm })
    }
    ElMessage.success('已儲存角色')
    roleOpen.value = false
    await refresh()
  } catch (err) {
    ElMessage.error(problemMessage(err))
  }
}
async function deleteRole(role: Role) {
  try {
    await ElMessageBox.confirm(`刪除角色「${role.name}」？`, '刪除角色', { type: 'warning', confirmButtonText: '刪除', cancelButtonText: '取消' })
  } catch {
    return
  }
  try {
    await rolesDestroy(role.id)
    ElMessage.success('已刪除')
    await refresh()
  } catch (err) {
    ElMessage.error(problemMessage(err))
  }
}

// ------------------------------------------------------------------ 授權
const bindingUser = ref<number | undefined>(undefined)
const bindings = useRoleBindingsList(computed(() => ({ page_size: 200, user: bindingUser.value })))
const bindForm = reactive<{ user: number | null; role: number | null; node: number | null }>({ user: null, role: null, node: null })
const bindTree = computed(() => tree.selectable('rbac.change'))
async function addBinding() {
  if (!bindForm.user || !bindForm.role || !bindForm.node) {
    ElMessage.warning('使用者、角色、業務線都要選')
    return
  }
  try {
    await roleBindingsCreate({ user: bindForm.user, role: bindForm.role, node: bindForm.node })
    ElMessage.success('已授權')
    await refresh()
  } catch (err) {
    ElMessage.error(problemMessage(err))
  }
}
async function removeBinding(id: number) {
  try {
    await roleBindingsDestroy(id)
    ElMessage.success('已移除授權')
    await refresh()
  } catch (err) {
    ElMessage.error(problemMessage(err))
  }
}

// ------------------------------------------------------------------ 有效權限
const who = ref<number | null>(null)
const effective = useUsersPermissions(computed(() => who.value ?? 0), { query: { enabled: computed(() => who.value !== null) } })
const effectiveRows = computed(() =>
  Object.entries(effective.data.value?.scopes ?? {}).map(([code, s]) => ({
    code,
    name: permName.value.get(code) ?? code,
    where: s.everything ? '全公司（含未歸屬）' : s.node_ids.map((id) => tree.flat.value.get(id)?.label ?? `#${id}`).join('、'),
  })),
)
</script>

<template>
  <div class="page">
    <section class="card">
      <div class="card-head">
        <b>權限管理</b>
        <span class="muted">權限 = 角色（能做什麼）× 業務線節點（對哪些資源）；綁在一個節點就涵蓋它底下所有服務和環境</span>
      </div>
      <el-tabs v-model="tab">
        <el-tab-pane label="角色" name="roles">
          <div class="bar">
            <el-button v-if="canEditRoles" type="primary" size="small" :icon="Plus" data-testid="new-role" @click="openRole(null)">新增角色</el-button>
            <span v-else class="muted">角色是全公司共用的，只有綁在公司節點的管理員能改</span>
          </div>
          <el-table :data="roles.data.value ?? []" size="small" data-testid="roles">
            <el-table-column label="角色" min-width="140">
              <template #default="{ row }">
                <b>{{ row.name }}</b> <span class="mono muted">{{ row.code }}</span>
                <el-tag v-if="row.builtin" size="small" type="info" class="ml">內建</el-tag>
              </template>
            </el-table-column>
            <el-table-column label="權限碼" min-width="380">
              <template #default="{ row }">
                <el-tag v-for="c in row.permissions" :key="c" size="small" effect="plain" class="perm">{{ permName.get(c) ?? c }}</el-tag>
              </template>
            </el-table-column>
            <el-table-column label="授權數" prop="binding_count" width="80" align="right" />
            <el-table-column v-if="canEditRoles" label="" width="130" align="right">
              <template #default="{ row }">
                <template v-if="!row.builtin">
                  <el-button size="small" link type="primary" :data-testid="`edit-role-${row.code}`" @click="openRole(row)">編輯</el-button>
                  <el-button size="small" link type="danger" @click="deleteRole(row)">刪除</el-button>
                </template>
              </template>
            </el-table-column>
          </el-table>
        </el-tab-pane>

        <el-tab-pane label="授權" name="bindings">
          <div v-if="canBind" class="bar bind-form" data-testid="bind-form">
            <el-select v-model="bindForm.user" filterable placeholder="使用者" size="small" style="width: 200px" data-testid="bind-user">
              <el-option v-for="u in users.data.value ?? []" :key="u.id" :label="`${u.name}（${u.username}）`" :value="u.id" />
            </el-select>
            <el-select v-model="bindForm.role" placeholder="角色" size="small" style="width: 150px" data-testid="bind-role">
              <el-option v-for="r in roles.data.value ?? []" :key="r.id" :label="r.name" :value="r.id" />
            </el-select>
            <el-tree-select v-model="bindForm.node" :data="bindTree" check-strictly default-expand-all placeholder="業務線節點" size="small" style="width: 240px" data-testid="bind-node" />
            <el-button type="primary" size="small" :icon="Plus" data-testid="bind-add" @click="addBinding">授權</el-button>
            <span class="muted">只能授出你自己在那個節點有的權限</span>
          </div>
          <div class="bar">
            <el-select v-model="bindingUser" clearable filterable placeholder="篩選使用者" size="small" style="width: 220px">
              <el-option v-for="u in users.data.value ?? []" :key="u.id" :label="`${u.name}（${u.username}）`" :value="u.id" />
            </el-select>
          </div>
          <el-table :data="bindings.data.value?.results ?? []" size="small" data-testid="bindings">
            <el-table-column label="使用者／群組" min-width="180">
              <template #default="{ row }">{{ row.user_detail?.name ?? row.group_name }}</template>
            </el-table-column>
            <el-table-column label="角色" prop="role_name" width="140" />
            <el-table-column label="業務線" min-width="220">
              <template #default="{ row }">{{ tree.flat.value.get(row.node)?.label ?? row.node_name }}</template>
            </el-table-column>
            <el-table-column label="建立時間" width="120">
              <template #default="{ row }">{{ fmtTime(row.created_at) }}</template>
            </el-table-column>
            <el-table-column v-if="canBind" label="" width="70" align="right">
              <template #default="{ row }">
                <el-button size="small" link type="danger" :icon="Delete" @click="removeBinding(row.id)" />
              </template>
            </el-table-column>
          </el-table>
        </el-tab-pane>

        <el-tab-pane label="有效權限" name="effective">
          <div class="bar">
            <el-select v-model="who" filterable placeholder="選一個使用者" size="small" style="width: 240px" data-testid="effective-user">
              <el-option v-for="u in users.data.value ?? []" :key="u.id" :label="`${u.name}（${u.username}）`" :value="u.id" />
            </el-select>
            <span class="muted">只顯示和你自己檢視範圍重疊的部分</span>
          </div>
          <el-table v-if="who" :data="effectiveRows" size="small" data-testid="effective">
            <el-table-column label="權限碼" width="170"><template #default="{ row }"><span class="mono">{{ row.code }}</span></template></el-table-column>
            <el-table-column label="名稱" prop="name" min-width="200" />
            <el-table-column label="範圍" prop="where" min-width="300" />
          </el-table>
        </el-tab-pane>
      </el-tabs>
    </section>

    <el-dialog v-model="roleOpen" :title="editingRole ? `編輯角色「${editingRole.name}」` : '新增角色'" width="620px">
      <el-form label-width="80px" data-testid="role-form">
        <el-form-item label="代碼"><el-input v-model="roleForm.code" :disabled="!!editingRole" placeholder="英數字，例如 dba" data-testid="role-code" /></el-form-item>
        <el-form-item label="名稱"><el-input v-model="roleForm.name" data-testid="role-name" /></el-form-item>
        <el-form-item label="說明"><el-input v-model="roleForm.description" type="textarea" :rows="2" /></el-form-item>
        <el-form-item label="權限碼">
          <el-checkbox-group v-model="roleForm.permissions" class="perm-groups">
            <div v-for="[group, list] in permGroups" :key="group" class="perm-group">
              <div class="perm-group-name">{{ group }}</div>
              <el-checkbox v-for="p in list" :key="p.code" :value="p.code" :data-testid="`perm-${p.code}`">{{ p.name }}</el-checkbox>
            </div>
          </el-checkbox-group>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="roleOpen = false">取消</el-button>
        <el-button type="primary" data-testid="role-save" @click="saveRole">儲存</el-button>
      </template>
    </el-dialog>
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
.bar {
  display: flex;
  gap: 8px;
  align-items: center;
  margin-bottom: 10px;
}
.perm {
  margin: 2px 4px 2px 0;
}
.perm-groups {
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.perm-group {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 2px 10px;
}
.perm-group-name {
  width: 56px;
  font-size: 12px;
  color: #6b7280;
}
.ml {
  margin-left: 6px;
}
.mono {
  font-family: ui-monospace, monospace;
}
.muted {
  color: #6b7280;
  font-size: 12px;
}
</style>
