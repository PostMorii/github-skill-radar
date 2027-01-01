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

### 3. 个性化实用度研判（对照 `config/profile.md` 过滤噪音）
优先级：**Gemini API（推荐） → 自定义 OpenAI 兼容 API → 免费 GitHub Models → 纯脚本兜底**。

- **评估逻辑**：脚本读取 [config/profile.md](config/profile.md) 中你的运行环境与已有工具链（不含任何敏感个人信息），把每个候选仓库判定为 `✅ 直接试用`、`💡 借鉴升级`、`👀 持续观察` 或 `❌ 已过滤`（macOS 专属、游戏/3D/币圈或与现有工具重复的直接淘汰），推送到微信的只有**核心总判断 + 高价值精选 + 极简过滤清单**，不用人肉刷十几条简介。
- **接入 Gemini API（推荐）**：
  1. 在 [Google AI Studio](https://aistudio.google.com/apikey) 创建一个 API Key（`AIza...` 开头）。
  2. 在仓库 **Settings → Secrets and variables → Actions → Secrets** 新增 `GEMINI_API_KEY`。
  3. 默认调用 **`gemini-2.5-flash`**；如需换模型（如 `gemini-2.5-pro` 或 `gemini-2.5-flash-lite`），在 **Variables** 里新增 `GEMINI_MODEL` 即可。
- **不填外部 Key**：自动尝试 GitHub Actions 内置免费的 **GitHub Models**；若额度受限则自动降级为纯脚本榜单。
- **完全关闭 AI**：在 Variables 中设 `ENABLE_AI_SUMMARY=0` 即可。

### 4. 手动试跑一次
进入仓库 **Actions → Weekly GitHub Skill & Tool Radar → Run workflow**：
- 首次建议先勾选 `dry_run` 预览效果（可在运行页的 Summary 直接看完整周报），确认满意后再取消勾选跑一次正式推送。
- 默认定时为 **每周一 09:00（北京时间）**，如需修改时间，直接编辑 `.github/workflows/weekly-radar.yml` 中的 `cron` 表达式即可。
