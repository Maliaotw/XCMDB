<template>
  <div class="page">
    <el-result icon="warning" title="沒有權限" sub-title="你的角色在這裡沒有權限，需要的話請管理員幫你綁定角色。">
      <template #extra>
        <el-button type="primary" @click="$router.push('/')">回儀表板</el-button>
      </template>
    </el-result>
  </div>
</template>
