<script setup>
import { data } from '../../skills/archive.data.js'
</script>

# SKILL.md 版本归档

安装时请让 Agent 阅读 [https://memu.so/SKILL.md](https://memu.so/SKILL.md)。这里保留各版本发布时的说明原文，其中的命令可能会安装较新的软件包。

<div v-if="data" class="vp-raw">
  <ul>
    <li v-if="data.channels.stable">最新稳定版（Stable）：<a href="/skills/stable/SKILL.md">{{ data.channels.stable }} SKILL.md</a></li>
    <li v-if="data.channels.beta">最新测试版（Beta）：<a href="/skills/beta/SKILL.md">{{ data.channels.beta }} SKILL.md</a></li>
    <li><a href="/skills/main/SKILL.md">main SKILL.md</a> — 仅供开发预览</li>
  </ul>
  <h2>全部归档版本</h2>
  <ul>
    <li v-for="version in data.versions" :key="version"><a :href="`/skills/${version}/SKILL.md`">{{ version }} SKILL.md</a></li>
  </ul>
</div>
<p v-else><a href="https://docs.memu.pro/zh/skills/">查阅线上版本归档</a></p>
