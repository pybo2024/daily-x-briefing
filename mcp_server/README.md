# X Workflow MCP Server (Cloud Run)

专为 **Gemini 网页版 / 手机 App（Custom apps）** 设计的无状态 Streamable HTTP MCP 服务，部署在 Google Cloud Run 上（个人用量基本在免费额度内，自带稳定 HTTPS 域名，无需电脑开机）。

## 提供的 6 个工具

| 工具 | 说明 | 建议 Gemini 权限 |
| :--- | :--- | :--- |
| `fetch_x_post` | 免登录读取 X/Twitter 推文、完整串推、长文 Note、X Article、引用推文与公开回复 | 始终允许 |
| `check_tweet_copy` | 校验推文文案（`<=280` 加权字数、全角中文标点、不以 `@` 开头、最多 1 个 `$SYMBOL`、0 个 `#Hashtag`） | 始终允许 |
| `get_publish_runs` | 查询 `quick_post.yml` 及简报工作流最近运行状态和链接 | 始终允许 |
| `check_gcp_nodes_traffic` | 核查 GCP 节点（`vpn-tw`/`vpn-jp`/`vpn-sg` 等）开关机状态、公网 IP 及本月/近 N 天出站入站流量 | 始终允许 |
| `publish_x_post` | 校验通过后触发 `pybo2024/daily-x-briefing` 的 `quick_post.yml` 发推（自动安全处理引用链接防 403） | **每次询问（防误发）** |
| `trigger_briefing_workflow` | 手动触发 `market_pulse.yml` / `daily_briefing.yml` / `weekly_video.yml` | 每次询问 |

## 3 分钟部署步骤（推荐直接用 Google Cloud Shell，本机免装任何工具）

### 1. 生成最小权限 GitHub Token
1. 打开 GitHub → **Settings → Developer settings → Personal access tokens → Fine-grained tokens → Generate new token**。
2. **Repository access**：只选 `Only select repositories` → `pybo2024/daily-x-briefing`。
3. **Permissions → Repository permissions**：仅需把 **Actions** 设为 **Read and write**，其他全留 No access。
4. 生成并复制 `github_pat_...`。

### 2. 一键部署到 Cloud Run
打开 [Google Cloud Shell](https://shell.cloud.google.com/?project=gen-lang-client-0733894106)（或本机已登录 `gcloud` 的终端），运行：

```bash
git clone https://github.com/pybo2024/daily-x-briefing.git
cd daily-x-briefing/mcp_server
chmod +x deploy.sh
GITHUB_TOKEN="github_pat_你的token" ./deploy.sh
```

脚本会自动：
- 生成 32 位高熵随机路径 `MCP_SECRET_PATH`；
- 构建镜像并部署到 `us-central1` Cloud Run（`min-instances=0`，不调用不计费）；
- 打印出你的专属 **Gemini Custom App MCP URL**：
  `https://x-workflow-mcp-xxxxx-uc.a.run.app/mcp-<32位随机密钥>`

> 如果后续更新代码重新部署，传入原来的 `MCP_SECRET_PATH` 即可保持 URL 不变：
> `MCP_SECRET_PATH="原密钥" GITHUB_TOKEN="github_pat_..." ./deploy.sh`

### 3. 接入 Gemini 网页版与手机端
1. 打开 [gemini.google.com](https://gemini.google.com) → 左下角 **设置 → 关联应用（或 个性化智能服务 → 关联应用）→ 添加自定义应用**。
2. 粘贴上面输出的完整 MCP URL 并保存。
3. 点进刚添加的应用，按上表设置权限（读推/校验设为「始终允许」，发推保留「每次询问」）。
4. 在网页版或手机 Gemini App 里直接 `@x-workflow-hub` 即可使用，例如：
   - `@x-workflow-hub 帮我读一下这条推文并按我的风格给 3 个引用点评方案：<x.com链接>`
   - `@x-workflow-hub 校验这段文案能不能发：<文案>`
   - `@x-workflow-hub 确认发布这段文案到 X`
