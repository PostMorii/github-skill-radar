# GitHub Skill & Tool Radar

纯云端运行的 GitHub 定时巡检雷达（基于 **GitHub Actions**，无需开电脑、零第三方 Python 依赖）。每周自动检索 4 大方向的最新高信号项目、跨周自动去重、归档 Markdown 周报，并推送到你的飞书 / Bark / 微信（Server酱）/ 企微。

## 追踪方向（可在 `config/tracks.json` 随时增删）

1. **Agent Skills 与插件生态**：`SKILL.md`、Antigravity / Claude Code / Codex 插件与技能
2. **MCP Server 与 AI 效率工具**：MCP、记忆系统、浏览器自动化、实用 CLI Agent
3. **Office / 商业分析 / 财报自动化**：Excel / PPT / 财务与数据分析开源工具
4. **本周飙升 AI / 效率新项目**：近 14 天新建且 Star 增速突出的开源工具

## 3 分钟启用步骤

### 1. 推送到你自己的 GitHub 仓库（建议设为 Private 私有库）
在 GitHub 新建一个空的私有仓库（例如 `github-skill-radar`），然后在本目录执行：

```powershell
git init -b main
git add .
git commit -m "init: weekly github skill radar"
git remote add origin https://github.com/<你的用户名>/github-skill-radar.git
git push -u origin main
```

### 2. 配置推送通知（任选其一或多个）
打开仓库页面 → **Settings → Secrets and variables → Actions → Secrets → New repository secret**：

| 推送方式 | Secret 名称 | 填写内容 |
| :--- | :--- | :--- |
| **飞书群机器人** | `FEISHU_WEBHOOK` | 群自定义机器人 Webhook URL（可选 `FEISHU_SECRET` 签名密钥） |
| **Bark（手机推送）** | `BARK_URL` | `https://api.day.app/<你的DeviceKey>` |
| **微信（Server酱）** | `SERVERCHAN_KEY` | Server酱 Turbo（`SCT...`）或 Server酱³（`sctp...`）的 SendKey |
| **企业微信机器人** | `WECOM_WEBHOOK` | 企微群机器人 Webhook URL |

> 若暂不填外部 Webhook，周报仍会自动归档到 `digests/YYYY-Www.md` 与 Actions Job Summary；在 **Variables** 里新增 `CREATE_ISSUE=1` 还可同步建 GitHub Issue（手机 GitHub App / 邮箱直接收提醒）。

### 3. AI 中文摘要（零外部 Key 开箱即用）
- 工作流默认开启 **GitHub Models**（复用 Actions 内置 `GITHUB_TOKEN` 的 `models: read` 免费额度，无需任何外部 API Key），自动为每个入选仓库写一句精炼中文点评。
- 若需换用自己的 OpenAI 兼容接口，在 Secrets 中填 `LLM_API_KEY`，并在 Variables 中按需填 `LLM_BASE_URL`、`LLM_MODEL`。
- 若想关闭 AI 摘要、纯脚本运行，在 Variables 中设 `ENABLE_AI_SUMMARY=0` 即可；即使模型额度受限也会自动降级为纯脚本榜单，不会中断推送。

### 4. 手动试跑一次
进入仓库 **Actions → Weekly GitHub Skill & Tool Radar → Run workflow**：
- 首次建议先勾选 `dry_run` 预览效果（可在运行页的 Summary 直接看完整周报），确认满意后再取消勾选跑一次正式推送。
- 默认定时为 **每周一 09:00（北京时间）**，如需修改时间，直接编辑 `.github/workflows/weekly-radar.yml` 中的 `cron` 表达式即可。
