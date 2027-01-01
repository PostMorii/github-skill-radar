# 个人技术栈与评估口径（供 AI 过滤与研判使用，不含任何敏感个人信息）

## 1. 运行环境与主工作流
- **主力系统**：Windows 11（PowerShell 5.1）+ Android 手机；不考虑仅限 macOS / Apple Silicon 的本地工具。
- **知识库架构**：Obsidian Markdown 为真相源，经 VerySync 跨 Windows 与手机实时同步。
- **主力 AI 工具**：Antigravity（本地插件、MCP、Skills、`AGENTS.md` 规则工作流）。
- **核心高频场景**：
  1. 商业分析、财务报表分析、行业研究与数据整理（Python / Excel / PDF / 网页信息提取）
  2. 高质量中文报告、多作者 PPT 合并与视觉排版（强调平实克制、去 AI 味、公式与版式兼容）
  3. Agent 自身提效：省 Token、减少轮次、精准记忆、文档轻量化读取、自动化脚本

## 2. 已有成熟工具（避免重复推荐，除非有明显代际优势或可借鉴设计）
- **长期记忆 (`self-memory`)**：Obsidian Markdown + SQLite FTS5，已具备 `topic_key` 原地覆写、工作区隔离、URL 噪声过滤、敏感信息脱敏、永久遗忘墓碑、慢任务复盘与上下文压缩提醒。
- **内容与文档工具链**：
  - B 站视频/课程/评论读取插件（`agy-bili`）
  - 文档轻量化预转技能（PDF/Office/HTML/大图转 Markdown 再读，省 Token）
  - 多人 PPT 无损合并与视觉 QA（`python-pptx` + Windows PowerPoint COM）
  - 兼容型 Excel 生成规范（`xlsxwriter` 预计算缓存 + 兼容公式）
  - 网页离线单文件打包技能、`obsidian-cli`、`defuddle`

## 3. 判定标准（宁缺毋滥，宁可只推 2 个真有用的，也不要凑数）
- **✅ 直接试用 (`install`, 8~10 分)**：Windows 可直接用（或极低成本适配）、解决当前工具链的真实空白、安装门槛合理、非纯营销壳子。
- **💡 借鉴升级 (`borrow`, 7~8 分)**：不必替换现有 Obsidian/Antigravity 体系（或平台受限），但源码/架构里有 1~2 个具体可抄的工程机制能用来升级现有技能或插件。
- **👀 持续观察 (`watch`, 6~7 分)**：方向切中高频场景，但目前太早期、文档不全或刚起步，先记一笔观察后续成熟度。
- **❌ 自动过滤 (`skip`, 1~5 分)**：
  - 仅限 macOS / iOS / Xcode 的工具
  - 游戏引擎 / 像素画 / 3D 建模 / 渗透测试 / 币圈交易机器人 / 纯链接导航清单
  - 与我已有工具高度重叠且没有明显优势的同类竞品
  - 只有概念口号、缺少实际可运行代码或清晰上手路径的噱头仓库
