<script setup>
import { data } from './archive.data.js'
</script>

# SKILL.md archive

For installation, give your agent [https://memu.so/SKILL.md](https://memu.so/SKILL.md). The archive preserves the original instructions for each release. Its commands may install a newer package.

<div v-if="data" class="vp-raw">
  <ul>
    <li v-if="data.channels.stable">Latest Stable: <a href="/skills/stable/SKILL.md">{{ data.channels.stable }} SKILL.md</a></li>
    <li v-if="data.channels.beta">Latest Beta: <a href="/skills/beta/SKILL.md">{{ data.channels.beta }} SKILL.md</a></li>
    <li><a href="/skills/main/SKILL.md">main SKILL.md</a> — development preview only</li>
  </ul>
  <h2>All archived versions</h2>
  <ul>
    <li v-for="version in data.versions" :key="version"><a :href="`/skills/${version}/SKILL.md`">{{ version }} SKILL.md</a></li>
  </ul>
</div>
<p v-else><a href="https://docs.memu.pro/skills/">Browse the published archive</a></p>
