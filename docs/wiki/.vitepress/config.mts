import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { defineConfig, type DefaultTheme } from 'vitepress'
import { withMermaid } from 'vitepress-plugin-mermaid'

const __dirname = path.dirname(fileURLToPath(import.meta.url))
const sidebarPath = path.resolve(__dirname, 'sidebar.json')

function loadSidebars(): Record<string, DefaultTheme.SidebarItem[]> {
  if (!fs.existsSync(sidebarPath)) {
    return {}
  }
  return JSON.parse(fs.readFileSync(sidebarPath, 'utf-8'))
}

const allSidebars = loadSidebars()
const enSidebars: DefaultTheme.SidebarMulti = {}
const zhSidebars: DefaultTheme.SidebarMulti = {}

for (const [key, items] of Object.entries(allSidebars)) {
  if (key.startsWith('/zh/')) {
    zhSidebars[key] = items
  } else {
    enSidebars[key] = items
  }
}

const base = process.env.VITEPRESS_BASE || '/The-Last-Math-Competition-AutoSolver/'

export default withMermaid(
  defineConfig({
    base,
    title: 'TLMC AutoSolver Wiki',
    description:
      'Bilingual DeepWiki architecture & source-code guide for TLMC AutoSolver, Dashboard Server (/mcp), Web Frontend, and Terminal TUI.',
    cleanUrls: false,
    lastUpdated: false,
    ignoreDeadLinks: false,

    head: [
      ['meta', { name: 'theme-color', content: '#2563eb' }]
    ],

    themeConfig: {
      search: {
        provider: 'local',
        options: {
          locales: {
            zh: {
              translations: {
                button: {
                  buttonText: '搜索文档',
                  buttonAriaLabel: '搜索文档'
                },
                modal: {
                  noResultsText: '无法找到相关结果',
                  resetButtonTitle: '清除查询条件',
                  footer: {
                    selectText: '选择',
                    navigateText: '切换',
                    closeText: '关闭'
                  }
                }
              }
            }
          }
        }
      },
      socialLinks: [
        {
          icon: 'github',
          link: 'https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver'
        }
      ]
    },

    locales: {
      root: {
        label: 'English',
        lang: 'en-US',
        title: 'TLMC AutoSolver Wiki',
        description:
          'DeepWiki architecture & codebase guide across Core Engine, Dashboard Server (/mcp), Web Frontend, and Terminal TUI.',
        themeConfig: {
          nav: [
            { text: 'Home', link: '/' },
            { text: 'Full-Stack', link: '/fullstack/' },
            { text: 'Core Engine', link: '/core/' },
            { text: 'Dashboard Server', link: '/dashboard-server/' },
            { text: 'Web Frontend', link: '/dashboard-frontend/' },
            { text: 'Terminal TUI', link: '/terminal/' },
            {
              text: 'Repositories',
              items: [
                {
                  text: 'AutoSolver Core',
                  link: 'https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver'
                },
                {
                  text: 'Dashboard Server',
                  link: 'https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server'
                },
                {
                  text: 'Dashboard Frontend',
                  link: 'https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend'
                },
                {
                  text: 'Terminal TUI',
                  link: 'https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal'
                }
              ]
            }
          ],
          sidebar: enSidebars,
          outline: {
            level: [2, 3],
            label: 'On this page'
          },
          docFooter: {
            prev: 'Previous chapter',
            next: 'Next chapter'
          },
          footer: {
            message: 'Generated with DeepWiki-Open & verified against TLMC AutoSolver source code (GPL-3.0).',
            copyright: 'Unofficial pipeline — not affiliated with RSI-Labs.'
          }
        }
      },
      zh: {
        label: '简体中文',
        lang: 'zh-CN',
        link: '/zh/',
        title: 'TLMC AutoSolver 架构百科',
        description:
          '覆盖全栈统一视图、核心证明与路由引擎、Dashboard 服务端 (/mcp)、Web 前端及 Terminal TUI 的双语源码 Wiki。',
        themeConfig: {
          nav: [
            { text: '首页', link: '/zh/' },
            { text: '全栈架构', link: '/zh/fullstack/' },
            { text: '核心引擎', link: '/zh/core/' },
            { text: 'Dashboard 后端', link: '/zh/dashboard-server/' },
            { text: 'Web 前端', link: '/zh/dashboard-frontend/' },
            { text: '终端 TUI', link: '/zh/terminal/' },
            {
              text: 'GitHub 仓库',
              items: [
                {
                  text: 'AutoSolver 主仓库',
                  link: 'https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver'
                },
                {
                  text: 'Dashboard Server 服务端',
                  link: 'https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server'
                },
                {
                  text: 'Dashboard Frontend 前端',
                  link: 'https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend'
                },
                {
                  text: 'Terminal TUI 终端客户端',
                  link: 'https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal'
                }
              ]
            }
          ],
          sidebar: zhSidebars,
          outline: {
            level: [2, 3],
            label: '本页目录'
          },
          docFooter: {
            prev: '上一章',
            next: '下一章'
          },
          returnToTopLabel: '回到顶部',
          sidebarMenuLabel: '章节导航',
          darkModeSwitchLabel: '外观主题',
          footer: {
            message: '基于 DeepWiki-Open 生成并经源码级事实核验（GPL-3.0 开源许可）。',
            copyright: '非官方社区项目，与 RSI-Labs 无关。'
          }
        }
      }
    },

    mermaid: {
      securityLevel: 'loose',
      flowchart: {
        htmlLabels: true,
        curve: 'basis'
      }
    },

    vite: {
      optimizeDeps: {
        include: ['mermaid', 'dayjs', '@braintree/sanitize-url']
      }
    }
  })
)

