import { defineConfig } from 'vitepress'

const repository = 'https://github.com/NevaMind-AI/memU'

export default defineConfig({
  title: 'memU',
  description: 'Memory across sessions and agents',
  srcDir: 'site',
  srcExclude: ['public/skills/**'],
  head: [['link', { rel: 'icon', type: 'image/png', href: '/memu-icon.png' }]],
  lastUpdated: true,
  sitemap: { hostname: 'https://docs.memu.pro' },
  locales: {
    root: {
      label: 'English',
      lang: 'en',
      themeConfig: {
        nav: [
          { text: 'Guide', link: '/guide/getting-started' },
          { text: 'Config', link: '/reference/configuration' },
          { text: 'Changelog', link: '/guide/changelog' },
          { text: 'SKILL.md', link: '/skills/' },
          { text: 'Contribute', link: '/development/documentation' },
          { text: 'memu.pro', link: 'https://memu.pro/' },
        ],
        sidebar: [
          { text: 'Start here', items: [
            { text: 'Getting started', link: '/guide/getting-started' },
            { text: 'Host adapters', link: '/hosts/' },
            { text: 'Configuration', link: '/reference/configuration' },
          ] },
          { text: 'Hosts: retrieval and memorization', items: [
            { text: 'Retrieval timing and format', link: '/hosts/retrieval' },
            { text: 'Memorization and extraction', link: '/hosts/memorize' },
            { text: 'Codex', link: '/hosts/codex' },
            { text: 'Claude Code', link: '/hosts/claude-code' },
            { text: 'pi', link: '/hosts/pi' },
            { text: 'Hermes', link: '/hosts/hermes' },
            { text: 'Cursor', link: '/hosts/cursor' },
            { text: 'OpenClaw', link: '/hosts/openclaw' },
            { text: 'WorkBuddy', link: '/hosts/workbuddy' },
          ] },
          { text: 'Development', items: [
            { text: 'Writing documentation', link: '/development/documentation' },
            { text: 'Architecture decisions', link: `${repository}/tree/main/docs/adr` },
            { text: 'Community tasks', link: `${repository}/blob/main/docs/community/tasks.en.md` },
            { text: 'Changelog', link: '/guide/changelog' },
            { text: 'SKILL.md', link: '/skills/' },
          ] },
        ],
      },
    },
    zh: {
      label: '简体中文',
      lang: 'zh-CN',
      description: '跨会话、跨 Agent 的共享记忆',
      themeConfig: {
        nav: [
          { text: '指南', link: '/zh/guide/getting-started' },
          { text: '配置', link: '/zh/reference/configuration' },
          { text: '更新日志', link: '/zh/guide/changelog' },
          { text: 'SKILL.md', link: '/zh/skills/' },
          { text: '参与贡献', link: '/zh/development/documentation' },
          { text: '官网', link: 'https://memu.pro/' },
        ],
        sidebar: [
          { text: '开始使用', items: [
            { text: '快速开始', link: '/zh/guide/getting-started' },
            { text: '宿主接入', link: '/zh/hosts/' },
            { text: '配置', link: '/zh/reference/configuration' },
          ] },
          { text: '宿主：检索与记忆', items: [
            { text: '检索时机与结果格式', link: '/zh/hosts/retrieval' },
            { text: '记忆沉淀与抽取', link: '/zh/hosts/memorize' },
            { text: 'Codex', link: '/zh/hosts/codex' },
            { text: 'Claude Code', link: '/zh/hosts/claude-code' },
            { text: 'pi', link: '/zh/hosts/pi' },
            { text: 'Hermes', link: '/zh/hosts/hermes' },
            { text: 'Cursor', link: '/zh/hosts/cursor' },
            { text: 'OpenClaw', link: '/zh/hosts/openclaw' },
            { text: 'WorkBuddy', link: '/zh/hosts/workbuddy' },
          ] },
          { text: '开发', items: [
            { text: '文档维护', link: '/zh/development/documentation' },
            { text: '架构决策', link: `${repository}/tree/main/docs/adr` },
            { text: '社区任务', link: `${repository}/blob/main/docs/community/tasks.md` },
            { text: '更新日志', link: '/zh/guide/changelog' },
            { text: 'SKILL.md', link: '/zh/skills/' },
          ] },
        ],
        outline: { label: '本页目录' },
        docFooter: { prev: '上一页', next: '下一页' },
        lastUpdated: { text: '最后更新' },
        langMenuLabel: '语言',
        returnToTopLabel: '返回顶部',
        sidebarMenuLabel: '菜单',
      },
    },
  },
  themeConfig: {
    logo: { src: '/memu-logo.png', alt: 'memU' },
    siteTitle: false,
    search: { provider: 'local' },
    socialLinks: [{ icon: 'github', link: repository }],
  },
})
