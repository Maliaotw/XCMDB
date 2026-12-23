<template>
  <div class="page">
    <el-result icon="info" title="找不到這個頁面">
      <template #extra>
        <el-button type="primary" @click="$router.push('/')">回首頁</el-button>
      </template>
    </el-result>
  </div>
</template>
