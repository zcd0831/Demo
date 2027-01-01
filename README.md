# 小游戏工坊 / Game Agent

用中文描述一个网页小游戏，Agent 会直接在数据目录里写出 HTML / JS / CSS，工作过程通过 SSE 时间线实时展示；生成完成后立即在右侧沙箱 iframe 中试玩，还能继续用对话修改。

当前版本是**单用户**应用：一个实例只接受一个口令用户使用，没有注册、多用户或角色权限。

## 当前能力

- **对话生成与修改**：在同一个游戏里持续发消息，Agent 用文件工具读写/编辑/删除多文件 HTML、JS、CSS（入口固定为 `index.html`，单游戏累计不超过 3MB）。
- **工作过程时间线**：每个 run 产生带自增 `seq` 的事件，包括旁白、工具调用与结果、文件变更、上下文摘要、思考内容，以及 `run.finished` / `run.failed` / `run.cancelled` 终态卡片；刷新页面或 SSE 断线重连后可按 `afterSeq` / `Last-Event-ID` 回放和补发。
- **沙箱预览**：右侧 iframe 使用 `sandbox="allow-scripts"`（不授予 `allow-same-origin`），游戏运行在 opaque origin 中，无法访问宿主页面、宿主存储或后端 API；预览响应带严格 CSP，游戏不能联网或引用外部资源。
- **口令登录**：单口令登录，会话默认 7 天；除登录与登录状态查询外的 `/api/*` 都需要有效会话。
- **文件系统持久化**：无数据库；游戏、消息状态与时间线事件都按游戏保存在数据目录中，重启后仍在。
- **静态校验与轮次结束**：本轮成功改过游戏文件（`write_file` / `edit_file` / `delete_file`）时，结束前必须有一次通过 `validate()` 的 `finish`；`validate()` 检查入口、HTML 结构、外部资源引用，并用 `node --check` 检查 JS 语法，校验失败会返回给模型继续修复。`read_file`、`list_files` 不算改动；本轮没有任何成功文件改动时不要求静态校验，模型自然结束也算成功，`run.finished` 的 summary 固定为“本轮未改动游戏文件。”，模型主动调用 `finish` 时沿用它的 summary。
- **新游戏先澄清**：系统提示要求 Agent 在新游戏需求不够明确时，先用 1–2 句话复述理解并提 2–4 个带推荐默认值的关键问题、不写文件，等用户回复后再开发；需求已具体或用户说“直接做”时直接开工；修改已有游戏只在有歧义时询问。澄清只是系统提示中的软约束，不拦截工具调用。
- **上下文预算**：长对话摘要的触发阈值跟随模型上下文窗口（`GAME_AGENT_CONTEXT_WINDOW_TOKENS` > 模型 profile 的 `max_input_tokens` > 128,000），达到窗口的 0.8 倍时压缩旧消息并保留最近 20 条。该预算只影响应用自身的摘要时机，不会改变模型 provider 的真实上下文窗口。
- **运行边界**：默认每轮最多 100 次工具调用、最长 600 秒（可用 `GAME_AGENT_MAX_TOOL_CALLS_PER_RUN` 与 `GAME_AGENT_RUN_TIMEOUT_SECONDS` 调整）；单次 `read_file` 默认 100,000 字符并可用 `GAME_AGENT_MAX_READ_CHARS` 调整；可随时停止。同一游戏同时只允许一个 run，不同游戏可并行。
- **首页入口**：登录后先进入浅色首页，输入想法即可创建新游戏并进入工作台；右上角“我的”可回到工作台或退出登录。首页与工作台之间不引入 URL 路由，刷新后按会话级存储恢复停留页面（存储不可用或工作台游戏列表加载失败时回到首页）。
- **模型模式**：`LLM_MODE=openai` 通过 `ChatOpenAI` 调用 OpenAI 兼容接口；`LLM_MODE=fake` 使用脚本化假模型，无需 API key，适合演示和测试。

## 前置条件

| 工具 | 要求 | 用途 |
| --- | --- | --- |
| Python | 3.13.x（`backend/pyproject.toml` 限定 `>=3.13,<3.14`；本次验证 3.13.5） | 后端 |
| [uv](https://docs.astral.sh/uv/) | 最新稳定版（本次验证 0.14.0） | 管理 Python 环境与依赖；`uv sync` 会创建 `backend/.venv` |
| [Node.js](https://nodejs.org/) | **20.19+ 或 22.12+**（Vite 8 的要求；建议 22 / 24，本次验证 v24.22.1） | 前端构建，以及后端运行时用 `node --check` 校验 JS 语法 |
| [pnpm](https://pnpm.io/installation) | 最新稳定版（本次验证 12.5.1） | 前端依赖与构建 |

Node 不只是前端工具：后端 `validate()` 会在运行时调用 `node --check` 检查游戏脚本，因此**后端进程的 `PATH` 中必须有 `node`**。缺少 Node 时，含 JavaScript 的游戏校验会失败，Agent 在有文件改动的轮次通常无法通过 `finish`（未改动文件的轮次跳过校验，不受影响）。`uv` 安装到 `~/.local/bin` 时 Makefile 会自动把它加入 `PATH`；手工执行 `uv` 命令前请确认它已在 `PATH` 中。

如果本机没有 Python 3.13，可先用 `uv python install 3.13` 安装。

## 安装依赖

在仓库根目录执行：

```bash
make install
```

它会运行 `cd backend && uv sync` 和 `cd frontend && pnpm install --frozen-lockfile`。首次安装需要网络。`make dev`、`make test`、`make build` 也会先自动执行该步骤。

## 环境变量

所有变量都从**进程环境**读取，没有配置文件。必须显式设置 `GAME_AGENT_DATA_DIR` 与 `APP_PASSWORD`；在 `LLM_MODE=openai`（默认）时还必须提供 `OPENAI_BASE_URL`、`OPENAI_API_KEY` 与 `OPENAI_MODEL`。缺失或取值非法时，后端启动失败并打印缺少的变量名，不会以无保护状态启动。

完整模板见 [`.env.example`](.env.example)，逐项说明如下：

| 变量 | 是否必填 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `GAME_AGENT_DATA_DIR` | 始终必填 | 无 | 数据目录的绝对路径。**必须位于仓库之外**（后端启动时会校验并拒绝仓库内目录），并且对后端进程可写；目录不存在时自动创建。服务器上示例为 `/var/lib/game-agent`；本地开发请改成当前用户可写的位置，例如 `/home/you/game-agent-data`。 |
| `APP_PASSWORD` | 始终必填 | 无 | 登录口令。请使用强口令；不存在其他用户或注册入口。 |
| `LLM_MODE` | 可选 | `openai` | `openai` 或 `fake`，不区分大小写。 |
| `OPENAI_BASE_URL` | `openai` 模式必填 | 无 | OpenAI 兼容接口地址，例如 `https://api.openai.com/v1` 或 `https://api.deepseek.com/v1`。 |
| `OPENAI_API_KEY` | `openai` 模式必填 | 无 | 模型服务的 API key。不要提交到版本库。 |
| `OPENAI_MODEL` | `openai` 模式必填 | 无 | 模型名，例如 `gpt-4o-mini`、`deepseek-chat`。 |
| `OPENAI_TEMPERATURE` | 可选 | `0.3` | 采样温度，范围 0–2。 |
| `OPENAI_MAX_TOKENS` | 可选 | `8192` | 单次模型回复的最大 token 数，正整数。 |
| `GAME_AGENT_CONTEXT_WINDOW_TOKENS` | 可选 | 模型 profile 的 `max_input_tokens`；识别不到回退 `128000` | 应用侧摘要预算使用的模型上下文窗口（tokens），正整数。优先级：本变量 > 模型 profile 的 `max_input_tokens` > `128000`。应填写模型真实的输入窗口；填得过小会导致频繁摘要、反复压缩旧消息，摘要模型调用变多，增加成本与延迟。只影响应用自身的摘要时机，不改变模型 provider 的真实上下文窗口，也与单次回复输出上限 `OPENAI_MAX_TOKENS` 无关。 |
| `GAME_AGENT_COOKIE_SECURE` | 可选 | `false` | 设为 `true` 时会话 cookie 带 `Secure`（HTTPS 部署应设置）。接受 `true`/`false`，也接受 `1`/`0`、`yes`/`no`、`on`/`off`。 |
| `GAME_AGENT_SESSION_TTL_SECONDS` | 可选 | `604800`（7 天） | 会话有效期，正整数（秒）。 |
| `GAME_AGENT_MAX_READ_CHARS` | 可选 | `100000` | `read_file` 单次读取的默认字符数与单次上限，正整数。仍支持 `offset` / `limit` 分页；文件超过单次上限时用 `offset` 继续读取。 |
| `GAME_AGENT_MAX_TOOL_CALLS_PER_RUN` | 可选 | `100` | 每轮工具调用次数上限，正整数；超限时本轮以 `run.failed` 结束。 |
| `GAME_AGENT_RUN_TIMEOUT_SECONDS` | 可选 | `600` | 每轮运行总超时（秒），正整数；超时后本轮以 `run.failed` 结束。 |

会话 cookie 由服务端签发：`httpOnly`、`SameSite=Lax`、`Path=/`；默认 7 天。会话保存在内存中，进程重启后全部失效，需要重新登录。

`LLM_MODE=fake` 时不访问外部模型，也不需要任何 `OPENAI_*` 配置（保留 `.env.example` 中的占位值即可，它们会被忽略）。fake 模式按固定脚本依次调用 `list_files`、`write_file`、`read_file`、`validate`、`finish`，生成一个“接星星”示例游戏。

### 上下文预算与模型窗口

长对话摘要的触发条件是已用 token 达到上下文窗口的 **0.8 倍**，触发后压缩旧消息并保留最近 **20 条**（使用 LangChain 内置的近似 token 计数）。窗口按以下优先级解析：

1. `GAME_AGENT_CONTEXT_WINDOW_TOKENS`（显式配置，正整数）；
2. 模型 profile 的 `max_input_tokens`（`ChatOpenAI` 内置 profile，例如 `gpt-4.1` 的 `max_input_tokens` 为 1,047,576）；
3. 两者都取不到时回退到 `128000`，并在服务端日志输出 warning 提示（不在前端显示）。

`GAME_AGENT_CONTEXT_WINDOW_TOKENS` 只影响应用自身的摘要预算，**不会设置或改变模型 provider 的真实上下文窗口**；`OPENAI_MAX_TOKENS` 仍只是单次回复的输出上限。模型不在内置 profile 中（例如 `deepseek-chat`）时，如果不显式设置该变量，就会按 128,000 回退，而不是自动使用模型实际更大的窗口。

该变量应填写模型真实的输入窗口：填得过小（或远低于模型实际窗口）会导致频繁触发摘要、反复压缩旧消息，摘要模型调用变多，从而增加成本与延迟。

## 快速开始（fake 模式，无需 API key）

1. 复制环境变量模板并编辑：

   ```bash
   cp .env.example .env
   ```

   至少修改以下三项：

   ```dotenv
   GAME_AGENT_DATA_DIR=/home/you/game-agent-data
   APP_PASSWORD=请换成你自己的口令
   LLM_MODE=fake
   ```

   `GAME_AGENT_DATA_DIR` 请使用**仓库之外**、当前用户可写的绝对路径。`.env` 已被 `.gitignore` 忽略，不要提交。

2. 启动开发环境：

   ```bash
   make dev
   ```

   它会先安装依赖、校验配置，然后同时启动后端（`127.0.0.1:8000`）和前端 Vite（`127.0.0.1:5173`）。`scripts/dev.sh` 会自动读取仓库根目录的 `.env`。终端看到服务就绪后，打开 <http://127.0.0.1:5173>。

3. 用 `APP_PASSWORD` 登录。

4. 点击左侧 **＋ 新建游戏**，选中它。

5. 在中间输入框发送一句中文需求，例如：

   > 做一个接星星的小游戏，支持键盘和触屏。

   fake 模式会走完整链路：时间线上出现旁白、工具调用与文件变更，最后出现本轮结束说明。它生成的是固定的“接星星”示例，不依赖输入的实际内容。

6. 右侧预览会在本轮正常结束后自动刷新，可以直接试玩；也可以点击 **刷新** 或 **新窗口打开**。之后继续发送消息，验证“生成 → 修改 → 再试玩”的循环。

7. 在终端按 `Ctrl+C` 同时停止前后端。

> `make dev` 读取 `.env` 只是本地开发的便利。手工启动后端时不会自动读取 `.env`，需要按下文“手工部署”自行导出环境变量。
>
> 也可以先检查配置：`cd backend && uv run python -m app --check`（需当前 shell 已导出所需变量）。它只校验配置并创建所需目录，然后退出；通过后还会打印解析出的运行上限（单次读取字符数、每轮工具调用上限、每轮超时秒数）。

## 接入真实模型

1. 在 `.env` 中设置 `LLM_MODE=openai`，并填写 OpenAI 兼容接口：

   ```dotenv
   LLM_MODE=openai
   OPENAI_BASE_URL=https://api.deepseek.com/v1
   OPENAI_API_KEY=sk-替换成你的密钥
   OPENAI_MODEL=deepseek-chat
   # 可选：模型不在内置 profile 中时，按模型真实输入窗口设置摘要预算
   # GAME_AGENT_CONTEXT_WINDOW_TOKENS=128000
   ```

   任何支持工具调用的 OpenAI 兼容 Chat Completions 接口都可以使用；换成其他服务时替换 `OPENAI_BASE_URL`、`OPENAI_API_KEY` 与 `OPENAI_MODEL` 即可。`OPENAI_TEMPERATURE`（默认 0.3）与 `OPENAI_MAX_TOKENS`（默认 8192）按需覆盖。若所选模型不在内置 profile 中（例如 `deepseek-chat`），请按模型文档设置 `GAME_AGENT_CONTEXT_WINDOW_TOKENS` 为模型真实的输入窗口；不设置时会回退 128,000。

2. 重新执行 `make dev`。缺少任一 `OPENAI_*` 必填项时启动会直接失败并给出提示。

3. 密钥只放在 `.env` 或部署环境变量中。`.env` 不入库，也不要贴到 issue、聊天记录或日志里。

4. 真实模型下的需求澄清与上下文窗口行为需要人工验证（自动化测试只断言系统提示与配置接线，不访问外部模型）：
   - 新建游戏后先发送一条模糊需求（例如“我想做一个游戏”），确认 Agent 先复述理解、提出 2–4 个带推荐默认值的问题且不写文件；回复“就按默认做”后再开始开发。若首条需求已具体或明确说“直接做”，应直接开工。
   - 验证摘要时，可在长对话前把 `GAME_AGENT_CONTEXT_WINDOW_TOKENS` 设为较小值（如 `4000`），确认时间线出现 `context.summarized`；验证完请改回模型真实的输入窗口。窗口过小会导致频繁摘要、反复压缩旧消息，摘要模型调用变多，增加成本与延迟。详见上文“上下文预算与模型窗口”。

**关于思考内容**：若模型返回思考/reasoning 字段，时间线会显示一个默认折叠的“思考”区。这是 best-effort 能力：不同 provider 返回思考内容的字段不同，`ChatOpenAI` 也只会保留标准字段；当前代码兼容 `additional_kwargs` / `response_metadata` 中的 `reasoning_content`、`reasoning`、`reasoning_text`、`thinking`，以及 `reasoning` / `thinking` 内容块，但某些端点可能完全不暴露思考内容。看不到思考不影响旁白、工具调用和游戏生成。请以 `.env` 配置的真实 provider 手工验证（自动化测试通过注入脚本化假模型验证接线，不访问外部模型）。

模型鉴权失败、限流、超时、连接失败等会转成可读的 `run.failed`，不会让请求一直挂住；每轮仍受工具调用次数与总时长限制（默认 100 次 / 600 秒，可用 `GAME_AGENT_MAX_TOOL_CALLS_PER_RUN` 与 `GAME_AGENT_RUN_TIMEOUT_SECONDS` 调整）。

## 轮次结束、静态校验与需求澄清

### 轮次结束与静态校验

一次运行是否要求静态校验，按**本轮有没有成功的文件改动**判定：`write_file`、`edit_file`、`delete_file` 任一成功即算改动；`read_file`、`list_files` 不算。

- **本轮没有成功改动**：`finish` 不执行静态校验，直接接受该轮；模型不调用 `finish` 而自然结束也算成功，此时 `run.finished` 的 `summary` 固定为“本轮未改动游戏文件。”。模型主动调用 `finish` 时沿用模型传入的 `summary`。
- **本轮有成功改动**：必须有一次通过静态校验的 `finish` 才能结束本轮；校验失败、错误文案与“错误返回给模型继续修复”的行为不变。只删除入口文件也算有改动，并会在结束时因缺少 `index.html` 而校验失败。
- 显式调用 `validate()` 工具本身的行为不变，始终校验当前游戏；变化只发生在无改动轮次的 `finish` 与结束判定。
- `run.finished` / `run.failed` / `run.cancelled` 的事件形状和前端逻辑不变。

### 新游戏澄清

- 新游戏需求不够明确时，Agent 先用 1–2 句话复述理解，再提出 2–4 个关键问题，每个问题带推荐默认值，并且本轮不写文件；用户回复后再开发，回复“就按默认做”时按推荐默认值开始。
- 首条需求已经足够具体，或用户明确说“直接做”时，可以直接开发；修改已有游戏只在需求有歧义时询问。
- 澄清只是系统提示中的**软约束**，不是硬性拦截：不拦截写文件工具，也没有新增工具、API 或硬门禁，是否询问由模型根据需求明确程度判断。
- **fake 模式仍按固定脚本一轮生成示例游戏，不会展示澄清流程**，这是预期行为；演示和既有测试不受影响。
- 真实模型是否遵守澄清流程需要人工验证；自动化测试只断言系统提示包含这些要求，并用脚本化假模型验证纯对话轮次行为。

## 常用命令

| 命令 | 作用 |
| --- | --- |
| `make install` | 安装后端（`uv sync`）与前端（`pnpm install --frozen-lockfile`）依赖。 |
| `make dev` | 安装依赖后同时启动后端与前端开发服务器；退出时清理两个进程。 |
| `make test` | 安装依赖后运行后端 `pytest`、前端 `tsc --noEmit` 类型检查与前端 Vitest 测试。 |
| `make build` | 安装依赖后运行前端类型检查与 `vite build`，产物在 `frontend/dist/`。 |

前端开发服务器把 `/api` 与 `/preview` 代理到 `http://127.0.0.1:8000`；部署时由同源反向代理接管。

## 数据与持久化

数据目录完全独立于仓库，启动时自动创建；结构如下：

```text
<GAME_AGENT_DATA_DIR>/
└── games/
    └── <gameId>/
        ├── meta.json      # id、title、createdAt、updatedAt
        ├── messages.json  # LangChain 消息状态（含上下文摘要）
        ├── events.jsonl   # 追加式 UI 事件，逐行带 seq
        ├── index.html     # 游戏入口（由 Agent 生成）
        └── ...            # 其他 .html / .js / .css 游戏文件
```

- **无数据库**：全部状态以文件形式保存在上述目录。备份或迁移时，停止服务后拷贝整个数据目录即可。
- **无版本历史**：没有快照、回滚或每轮归档；每轮成功写入直接覆盖当前文件。需要保留旧版本请在操作前自行备份数据目录。
- **重启后数据保留，登录态失效**：游戏列表、消息与事件在服务重启后仍存在；由于会话在进程内存中，重启后需要重新登录。后端按单进程运行，请不要启用多个 worker 或多实例。
- **中断 run 的收尾**：进程重启时，启动过程会给未到终态的 run 补一条 `run.failed`（“服务重启导致本轮运行中断……”），并清理消息状态中未配对的 tool call，保证下一轮请求仍能被模型接口接受。
- **删除游戏即删除目录**：`DELETE /api/games/{id}`（界面上的“删除”并确认后）会移除 `games/{id}/` 整个目录，不可恢复；预览也随之 404。
- **启动时重建列表**：服务启动扫描 `games/`；无法识别的目录会被跳过，不会让启动失败。
- Agent 只能操作游戏目录内的 `.html` / `.js` / `.css` 文件；`meta.json`、`messages.json`、`events.jsonl` 对它不可见、不可写，预览也不会暴露这些内部文件。
- `events.jsonl` 只追加、不裁剪；没有自动清理或日志压缩。

## 手工部署

仓库**不提供** Dockerfile、docker-compose、systemd 或 nginx 配置产物，下面只说明手工部署步骤；反向代理配置片段仅作示意，请按实际环境维护。

### 1. 准备后端环境与变量

数据目录放在仓库之外，并由运行服务的用户拥有：

```bash
sudo install -d -o gameagent -g gameagent /var/lib/game-agent
```

至少导出以下变量（生产环境建议由你的进程管理器注入，而不是依赖仓库里的 `.env`）：

```bash
export GAME_AGENT_DATA_DIR=/var/lib/game-agent
export APP_PASSWORD='替换成强口令'
export LLM_MODE=openai
export OPENAI_BASE_URL=https://api.openai.com/v1
export OPENAI_API_KEY='sk-...'
export OPENAI_MODEL=gpt-4o-mini
# 仅在 HTTPS 对外提供服务时设置：
export GAME_AGENT_COOKIE_SECURE=true
```

如果本地想用仓库根目录的 `.env` 手工启动，可以用 `set -a; . ./.env; set +a` 加载后再启动。

### 2. 启动后端

```bash
cd backend
uv run python -m app
```

后端只监听 `127.0.0.1:8000`。请用进程管理器让它常驻，并由反向代理对外提供入口；不要直接暴露 8000 端口。首次部署前先执行 `make install`。

### 3. 构建前端

在仓库根目录：

```bash
make build
```

产物位于 `frontend/dist/`。它必须部署在站点**根路径**（Vite 的 `base` 为 `/`），并且与 `/api`、`/preview` 保持**同源**，因为前端请求使用相对路径、登录 cookie 也绑定在同源上。

### 4. 同源托管 `dist/` 并反向代理

用 Nginx、Caddy 或其他静态服务器托管 `frontend/dist/`，并把 `/api` 与 `/preview` 反向代理到 `http://127.0.0.1:8000`。Nginx 关键配置片段（TLS 证书、日志等请按实际环境补齐）：

```nginx
server {
    listen 443 ssl;
    server_name game.example.com;

    root /srv/game-agent/frontend/dist;
    index index.html;

    location / {
        try_files $uri $uri/ /index.html;
    }

    location /api {
        proxy_pass http://127.0.0.1:8000;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-Proto $scheme;
        # SSE 需要及时刷新，不能缓冲。
        proxy_buffering off;
        proxy_read_timeout 1h;
    }

    location /preview {
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host $host;
    }
}
```

要点：

- 不要剥离 `/preview` 响应中的 `Content-Security-Policy`、`X-Content-Type-Options` 头；它们负责沙箱预览的安全策略。
- SSE 路径必须关闭代理缓冲并放宽读超时，否则时间线会出现整段延迟。
- `/preview` 路由本身不要求登录（沙箱 iframe 的子资源请求不会携带会话 cookie），它依赖随机不可猜的 `gameId` 与目录约束来保护数据；因此不要直接暴露后端，也不要把 `/api` 或 `/preview` 指向其他不受控服务。
- Caddy 可用 `reverse_proxy` 做同样的分流；请确认代理对 `text/event-stream` 关闭缓冲或即时刷新。

Caddy 的等价配置示例（注意把 `encode` 只放在静态文件 handle 里，不要套到 `/api` 上；`flush_interval -1` 明确关闭代理缓冲）：

```caddy
game.example.com {
    root * /srv/game-agent/frontend/dist

    handle /api/* {
        reverse_proxy 127.0.0.1:8000 {
            flush_interval -1
        }
    }

    handle /preview/* {
        reverse_proxy 127.0.0.1:8000
    }

    handle {
        encode zstd gzip
        try_files {path} /index.html
        file_server
    }
}
```

如果时间线停在“正在连接事件流”，先在浏览器 DevTools 查看 `/api/games/<id>/stream` 请求是否已经拿到 `200` 与 `content-type: text/event-stream` 响应头：若没有响应头，通常是反向代理或外层网关在缓冲；检查 Caddyfile 中是否把 `encode` 套到了 `/api`、是否设置了 `response_buffers`，以及 Caddy 前面是否还有另一层代理。若响应头已经到达，则不是代理缓冲问题，再检查浏览器端的 EventSource 与前端构建版本。

### 5. HTTPS 与会话 cookie

通过 HTTPS 访问时，将会话 cookie 设为 `Secure`：设置 `GAME_AGENT_COOKIE_SECURE=true`（推荐），或由反向代理转发 `X-Forwarded-Proto: https` 让服务自动识别。设置 `true` 后如果仍用纯 HTTP 登录，浏览器不会回传 cookie，表现为登录后立刻又回到登录页。

### 6. 上线前验证

1. 打开对外地址，用 `APP_PASSWORD` 登录。
2. 新建游戏，发送一句话，观察时间线（旁白、工具调用、文件变更）是否实时出现。
3. 本轮正常结束后，右侧预览能直接试玩；点击“新窗口打开”也能加载。
4. 检查未登录访问 `/api/games` 返回 401，登录后正常；`/api/auth/status` 可匿名查询。
5. 如果用真实模型，确认所选 provider 支持工具调用；模型配置错误会以 `run.failed` 显示。
6. 如果用真实模型，再发送一条模糊的新游戏需求，确认 Agent 先复述理解并提问、不写文件，回复“就按默认做”后才开始开发；该行为依赖系统提示，需人工验证（fake 模式不会展示澄清步骤）。

## 已知边界与限制

- **单用户**：只有口令登录，没有注册、多用户、角色权限、SSO 或其他认证方式。
- **无版本历史**：没有游戏快照、回滚与每轮版本对比；同一游戏不支持并发编辑（同一时间只能有一个 run），不同游戏可以并行。
- **无模型自动标题**：新游戏默认标题“未命名游戏”，需要手动改名；没有自动分类或标签。
- **仅 HTML / JS / CSS 文本产物**：不支持图片、音频等二进制素材，也不支持外部 CDN 或远程资源；游戏不能联网。
- **不做无头浏览器运行时校验**：`validate()` 只做静态检查（入口、HTML 结构、外部引用、`node --check` 语法检查），不执行游戏，也不保证自动修复运行期逻辑错误。
- **Agent 权限受限**：没有 shell、包安装或联网能力，只能通过受限的文件工具操作当前游戏目录。
- **重启不恢复进行中的 run**：服务重启后会把被中断的 run 补记为失败；登录态同样不会恢复。已完成的文件、消息和事件保留。
- **无浏览器 E2E 测试**：前端有基于 Vitest + jsdom + Testing Library 的 App 级测试 seam，`make test` 会运行前端测试；视觉样式以真实浏览器在桌面和移动端宽度下人工核对，不做浏览器 E2E 或像素级视觉回归。后端主要行为测试走 HTTP/SSE API，另有进程级启动配置测试与取消/超时测试所需的慢工具、超时注入等测试辅助。
- **无自动清理**：不自动清理数据目录，也不压缩事件日志。
- **不提供部署产物**：仓库不包含 Dockerfile、docker-compose、systemd、nginx 配置或自动部署脚本，只有本文的手工部署说明。
- **无游戏市场能力**：没有分享、排行榜、协作、评论、审核或模型自动分类等功能。

## 开发与测试

- 主要行为测试走**后端 HTTP/SSE API**：`backend/tests/` 通过 ASGI 进程内接口驱动 FastAPI 应用，并在模型接入点注入按场景脚本化的假模型（与 `LLM_MODE=fake` 使用同一替换点）；测试使用临时数据目录和固定口令，不访问外部模型或网络 API。
- 另有少量测试辅助，不改变“以 HTTP 行为断言”的原则：`test_startup_config.py` 直接启动 `python -m app --check` 验证进程级启动配置（缺失/非法环境变量、仓库内数据目录，以及解析出的运行上限默认值与覆盖值）；取消、超时与工具错误测试通过 `create_app` 的 `tools_factory`（注入慢工具或会抛异常的工具）与 `run_timeout_seconds` 缩短等待，断言仍基于 HTTP 响应、SSE 事件与落盘文件。工具/模型工厂的字段级断言不作为测试目标。
- 本轮相关覆盖：纯对话结束语义（自然结束的固定 summary、无改动 `finish`、只读轮次、写入后校验与删除入口）在 `test_validate.py`；澄清工作流程与无文件改动轮次校验规则的系统提示在 `test_clarification.py`；摘要阈值与上下文窗口优先级/回退在 `test_summarization.py`；读取上限、工具调用次数与超时的行为在 `test_files.py` / `test_runs.py`；运行上限的默认值/覆盖值通过 `--check` 在 `test_startup_config.py` 中检查，四个新变量的非法值启动失败也在 `test_startup_config.py`。
- 工具进度覆盖：模型流式生成参数期间的 pending 卡与 `tool.progress`（首片立即出卡、名称首次补全、无增长/重复名称不重发、500ms 节流、SSE 回放与 `tool.started` 转换）在 `test_tool_progress.py`；前端“工具”降级显示、同一 `callId` 原地补全名称与正式卡转换在 `tool-progress.test.tsx`。
- 前端 App 级测试位于 `frontend/src/__tests__/`：渲染整个应用，只在 HTTP（`fetch`）与事件流（`EventSource`）边界换成内存假实现，用真实的 `sessionStorage` / `localStorage` 驱动刷新恢复与选中游戏恢复，断言用户可见页面与发出的请求；不启动后端或真实模型。前端不做浏览器 E2E 或像素级视觉回归，视觉改动在真实浏览器中按桌面与移动端宽度人工核对。
- `make test` 运行后端 `pytest`、前端类型检查与前端 Vitest 测试；`make build` 验证生产构建。
- 人工验证完整链路请用 `LLM_MODE=fake`：登录、新建、发消息、观察时间线、预览、停止/继续，全程不需要 API key；fake 模式固定一轮生成，不会展示澄清流程，澄清与上下文窗口需按真实模型说明人工验证。
- `.env` 已在 `.gitignore` 中；数据目录必须位于仓库外，且没有为它设置忽略规则。不要把密钥、数据目录或构建产物提交到版本库。

## 目录结构

```text
.
├── backend/
│   ├── app/            # FastAPI 应用、Agent 接入点、文件工具、校验、事件与运行管理
│   └── tests/          # HTTP/SSE API 测试
├── frontend/
│   ├── src/            # React + TypeScript 首页、登录页与工作台
│   ├── src/__tests__/  # 前端 App 级测试
│   └── vite.config.ts  # 开发时代理 /api 与 /preview
├── scripts/dev.sh      # make dev 的启动脚本，读取 .env 并同时启动前后端
├── Makefile
├── .env.example        # 环境变量模板
└── README.md
```

## 常见问题

**启动时报缺少必需的环境变量。** 检查 `.env`（`make dev` 会读取）或当前 shell 是否导出了 `GAME_AGENT_DATA_DIR`、`APP_PASSWORD`；`LLM_MODE=openai` 时还需要 `OPENAI_BASE_URL`、`OPENAI_API_KEY`、`OPENAI_MODEL`。只想先跑通链路可设置 `LLM_MODE=fake`。也可以用 `cd backend && uv run python -m app --check` 先检查。

**登录成功但刷新后又回到登录页。** 若把 `GAME_AGENT_COOKIE_SECURE` 设为 `true`，确认实际是用 HTTPS 访问（纯 HTTP 下浏览器不会回传 Secure cookie）；同时确认反向代理原样转发 `Set-Cookie`。服务重启后内存会话清空，也需要重新登录。

**校验一直报找不到 Node。** 后端进程的 `PATH` 中没有 `node`。安装 Node（20.19+ 或 22.12+）并确保启动后端的环境能看到它；`node --check` 是校验的一部分，缺少 Node 时含 JavaScript 的校验会失败，Agent 在有文件改动的轮次通常无法通过 `finish`（未改动文件的轮次跳过校验，不受影响）。

**为什么没有看到思考内容？** 思考区是 best-effort：取决于 provider 是否返回、以什么字段返回，以及 `ChatOpenAI` 是否保留。看不到不影响旁白与工具过程。

**预览空白或资源 404。** 确认已经写入 `index.html`（本轮正常结束、失败或停止后都会保留已写文件，预览也会在终态自动刷新）；游戏内资源必须用相对路径引用，且只能是 `.html` / `.js` / `.css` 游戏文件。修复后点击“刷新”或再发一条消息。

**端口被占用。** 开发服务器固定使用 `127.0.0.1:8000` 与 `127.0.0.1:5173`（Vite 开了 `strictPort`），请先结束占用这些端口的旧进程。
