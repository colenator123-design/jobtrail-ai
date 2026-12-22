# JobTrail AI｜求職投遞追蹤助理

把「看職缺 → 比對技能 → 記錄投遞 → 記得追蹤」這段原本靠 Excel 和記憶的求職流程，改造成 **AI 初步分析＋人工決策＋自動提醒** 的工作流。

- **n8n**：手機填表收職缺、每天提醒追蹤、每週推送求職週報到 Discord
- **FastAPI**：所有業務規則的唯一入口
- **FastMCP**：讓 Claude 等 AI Agent 直接查詢、更新投遞狀態、模擬面試
- **Ollama（本機 LLM）**：抽取職缺技能、產生面試題目；模型掛掉時自動改用規則
- **PostgreSQL＋Alembic**：資料庫 schema 有版本紀錄，CI 會檢查模型與 migration 是否一致
- **GitHub Actions**：Lint、測試、Prompt 評估門檻、migration 檢查、Trivy 掃描、容器 smoke test，最後發布映像檔到 GHCR

### 30 秒介紹

> 我在找工作時發現，每看一個職缺都要花十幾分鐘讀內容、比對自己的技能，投遞後也常忘記追蹤。所以我把這個流程拆開：可以寫成規則的部分（狀態流轉、追蹤天數、符合度分數）交給程式；需要理解文字的部分（從職缺抽出技能、產生面試題）交給 LLM，並且用 schema 驗證、對照原文，去掉模型自己編的內容。n8n 負責收件和排程提醒，FastMCP 讓我可以直接問 Claude「我這週該追蹤哪些公司」。我也做了評估資料集量測抽取品質，並放進 CI 當作門檻。

---

## 實際運作畫面

以下截圖都來自本機實際執行（Docker Compose＋n8n 3.7.4＋本機 Ollama `qwen3:1.7b`），職缺資料使用虛構公司。所有截圖在 [docs/screenshots/](docs/screenshots/)。

| 手機填表收職缺 | n8n 執行成功（表單 → AI 分析 → 通知） |
|---|---|
| <img src="docs/screenshots/01_n8n_form_mobile.png" width="260"> | <img src="docs/screenshots/06_n8n_intake_execution.png" width="560"> |

**通知內容**：符合度由程式計算，面試題由 LLM 產生

<img src="docs/screenshots/15_notification_card.png" width="720">

**每日追蹤提醒**：判斷有待辦才送出

<img src="docs/screenshots/07_n8n_daily_execution.png" width="720">

**FastMCP**：AI Agent 透過工具操作，違規的狀態變更會被拒絕

<img src="docs/screenshots/14_mcp_session.png" width="720">

**Prompt 評估**：真模型（混合抽取）對照只用規則

<img src="docs/screenshots/11_eval_results.png" width="720">

**CI/CD**：GitHub Actions 全部通過

<img src="docs/screenshots/13_github_actions.png" width="720">

---

## 對應職缺能力

| 職缺要求 | 本專案的實作 |
|---|---|
| 工作流自動化（n8n／Make／Dify） | 3 個 n8n 工作流：表單收件 → AI 分析 → Discord 通知；每日追蹤提醒；每週週報。n8n 只負責觸發與轉送，規則都在 API，可以測試 |
| API 串接與後端（FastMCP／FastAPI／Python） | FastAPI REST API＋FastMCP server（8 個 tools、1 個 prompt），兩者共用同一個 service 層，規則不會被繞過 |
| 提示詞工程與上下文管理 | Prompt 版本化、JSON Schema 受限輸出、驗證失敗時把錯誤餵回模型重試、對照原文（grounding）、過濾 prompt injection、依段落優先順序分配 token 預算、評估資料集 |
| 商務分析與流程再造 | [docs/process_reengineering.md](docs/process_reengineering.md)：原流程與新流程對照、每個步驟由誰負責、用哪些指標驗證成效（`/api/stats`） |

---

## 系統架構

```mermaid
flowchart LR
    Phone[手機／瀏覽器<br/>n8n 表單] --> N8N[n8n<br/>工作流與排程]
    Claude[Claude Desktop / Claude Code<br/>AI Agent] -->|MCP stdio / HTTP| MCP[FastMCP server]
    N8N -->|REST + X-API-Key| API[FastAPI]
    API --> SVC[service 層<br/>狀態規則、追蹤規則、統計]
    MCP --> SVC
    SVC --> AI[AI 管線<br/>抽取 → 驗證 → grounding → 比對]
    AI -->|JSON Schema 受限輸出| Ollama[Ollama 本機 LLM]
    AI -. 模型失敗 .-> Rules[規則／技能字典]
    SVC --> PG[(PostgreSQL<br/>jobs / analyses / events)]
    N8N -->|Webhook| Discord[Discord 頻道]
    N8N --> PG2[(PostgreSQL<br/>n8n 自己的資料庫)]
```

**設計原則：LLM 負責理解文字，程式負責決定什麼可以存進資料庫。**

| 交給程式（確定、可測試） | 交給 LLM（需要理解語言） |
|---|---|
| 狀態流轉規則（saved → applied → interviewing → offer） | 從職缺抽出必備／加分技能 |
| 追蹤提醒天數（以 Asia/Taipei 日期計算） | 寫職缺摘要 |
| 技能符合度分數（必備技能權重 2、加分技能權重 1） | 依技能缺口產生面試題目 |
| 統計：回覆率、平均回覆天數、最常缺少的技能 | |

---

## AI 管線：不是「呼叫一次 LLM」

```text
職缺原文
  │ 1. sanitize：移除「忽略以上指令」這類想操控模型的句子
  │ 2. prepare_jd：依段落分優先順序，在 token 預算內先放「工作內容／條件／加分」，
  │               最後才放「公司介紹／福利」，再還原成原本的順序
  ▼
Ollama（temperature 0、JSON Schema 受限輸出、Prompt 版本 jd-extract-v1）
  │ 3. Pydantic 驗證；失敗時把錯誤訊息回饋給模型重試一次
  │ 4. grounding：原文找不到的技能、年資、公司名稱一律移除，並記錄警告
  │ 5. 混合抽取：模型漏掉、但字典在需求段落找得到的技能，用規則補上
  │ 6. 模型連不上或兩次輸出都不合格 → 完全改用規則，服務不中斷
  ▼
技能比對（程式計算分數）→ 面試題（LLM 只收到結構化摘要，related_skill 必須是職缺裡的技能）
  ▼
每次分析都存成一筆 job_analyses：provider、prompt_version、是否降級、警告、token 使用量
```

### 用評估資料集驅動 Prompt 迭代

`evals/jd_cases.json` 有 8 份標註好的職缺（中英文、字典外的工具、prompt injection、超長公司介紹）。執行 `scripts/run_eval.py` 會計算技能的 Precision、Recall、F1，以及必備／加分分類正確率和年資正確率。

| 版本 | F1 | Precision | Recall | 發現與修正 |
|---|---|---|---|---|
| v0：Pydantic 預設 schema | 0.00 | — | — | 有預設值的欄位不在 `required` 裡，Ollama 的受限解碼讓模型直接省略技能欄位 |
| v1：所有欄位設為必填 | 0.64 | 0.89 | 0.50 | 1.7B 小模型抓到的技能大多正確，但漏掉一半 |
| v2：混合抽取＋字典外技能正規化 | **0.98** | 0.98 | 0.98 | 模型負責字典外的工具（Power Automate、Airflow），字典負責召回率 |
| 對照組：只用規則 | 0.95 | 0.98 | 0.92 | 字典外的工具一律抓不到 |

模型：`qwen3:1.7b`（本機 CPU/Metal），平均每份職缺 2.9 秒。

> 限制：資料集只有 8 題，而且是我和技能字典一起設計的，數字偏樂觀。這組數字的用途是「改 prompt 或換模型時能否發現退步」，不代表在真實職缺上的準確率。下一步是收集 30–50 份真實職缺重新標註。

CI 不能跑本機模型，所以 CI 的門檻是「規則層 F1 ≥ 0.9」，用來防止字典或段落判斷改壞；真模型評估在本機執行，報告存在 `evals/reports/`。

---

## 快速開始

### 1. 一鍵啟動（Docker Compose）

```bash
cp .env.example .env          # 填入 POSTGRES_PASSWORD、DISCORD_WEBHOOK_URL
ollama pull qwen3:1.7b        # 可省略：沒有模型時會自動改用規則
docker compose up -d --build
```

| 服務 | 網址 |
|---|---|
| API 文件 | http://localhost:8000/docs |
| n8n | http://localhost:5678 |

`migrate` 是一次性的容器，執行 `alembic upgrade head` 成功後，API 才會啟動。

### 2. 匯入 n8n 工作流

```bash
docker compose exec n8n n8n import:workflow --separate --input=/workflows
# 啟用（n8n 3.x 稱為 publish）
for id in jobtrailIntake01 jobtrailDaily002 jobtrailWeekly03; do
  docker compose exec n8n n8n publish:workflow --id=$id
done
docker compose restart n8n
```

工作流 JSON 有固定的 ID，重複匯入只會更新、不會產生重複的工作流。工作流透過 `$env` 讀取 `JOBTRAIL_API_URL`、`JOBTRAIL_API_KEY`、`DISCORD_WEBHOOK_URL`。表單網址是 `http://localhost:5678/form/38d98104-bb0a-532e-90a3-9f4a3477ec19`；每日和每週工作流另外有「手動執行」節點，方便在介面上測試。

| 工作流 | 觸發 | 動作 |
|---|---|---|
| `01_job_intake` | n8n 表單（手機也能填） | `POST /api/jobs` → `GET /api/jobs/{id}/card` → Discord |
| `02_daily_followups` | 每天 09:00 | `GET /api/digest/daily` → 有待辦才發送 |
| `03_weekly_report` | 每週一 09:30 | `GET /api/digest/weekly` → Discord |

> 已在 n8n 3.7.4 實際驗證：表單送出 → 建立職缺（Ollama 分析）→ 通知卡片 → Webhook；每日和每週工作流都以 CLI 執行成功。CI 另外會檢查節點連線，以及呼叫的 API 路徑都存在於 OpenAPI 文件中。

### 3. 連接 Claude（MCP）

Claude Code：

```bash
claude mcp add jobtrail -- uv run --directory /絕對路徑/jobtrail_ai python -m app.mcp_server
```

Claude Desktop（`claude_desktop_config.json`）：

```json
{
  "mcpServers": {
    "jobtrail": {
      "command": "uv",
      "args": ["run", "--directory", "/絕對路徑/jobtrail_ai", "python", "-m", "app.mcp_server"],
      "env": {
        "JOBTRAIL_DATABASE_URL": "postgresql+psycopg://jobtrail:你的密碼@localhost:5432/jobtrail"
      }
    }
  }
}
```

可以這樣問：「我今天該追蹤哪些公司？」「把 #3 改成面試中，備註一面在週五」「用 interview_prep 幫我模擬 #5 的面試」。

| MCP tool | 用途 |
|---|---|
| `add_job` | 收錄職缺並分析 |
| `list_jobs` / `get_job` | 摘要清單／單一職缺細節（職缺原文要另外指定才會附上，而且會截斷） |
| `update_status` / `add_note` | 更新狀態（不合法的跳轉會回傳錯誤）／記錄追蹤 |
| `followups_due` / `pipeline_stats` | 今日待辦／漏斗統計 |
| `update_profile` | 更新個人技能 |
| prompt `interview_prep` | 模擬面試開場，只帶結構化摘要 |

### 4. 本機開發

```bash
docker compose up -d db
uv sync
uv run alembic upgrade head
uv run uvicorn app.main:app --reload
uv run pytest --cov=app
uv run python scripts/run_eval.py --provider ollama   # 真模型評估
```

---

## API

| 方法 | 路徑 | 說明 |
|---|---|---|
| GET | `/health`、`/ready` | 存活檢查／資料庫就緒檢查（不需要 API Key） |
| GET, PUT | `/api/profile` | 個人技能與年資 |
| POST | `/api/jobs` | 收錄職缺，預設會立即分析 |
| GET | `/api/jobs?status=applied` | 清單 |
| GET, DELETE | `/api/jobs/{id}` | 細節（含時間軸）／刪除 |
| POST | `/api/jobs/{id}/analyze` | 更新個人技能或 prompt 後重新分析 |
| POST | `/api/jobs/{id}/status` | 狀態流轉，不合法時回傳 409 |
| POST | `/api/jobs/{id}/notes` | 備註或追蹤紀錄（會重設追蹤天數） |
| GET | `/api/jobs/{id}/card` | 新職缺通知文字 |
| GET | `/api/followups/due` | 今日待追蹤 |
| GET | `/api/digest/daily`、`/api/digest/weekly` | 給 n8n 轉送的訊息 |
| GET | `/api/stats` | 流程成效指標 |

設定 `JOBTRAIL_API_KEY` 後，所有 `/api/*` 請求都必須帶 `X-API-Key`，比對使用 constant-time compare。

---

## CI/CD

```text
push / pull request
├─ test（PostgreSQL service container）
│   ├─ ruff check、ruff format --check
│   ├─ alembic upgrade → alembic check（模型與 migration 一致）→ downgrade base → upgrade（可回滾）
│   ├─ pytest --cov-fail-under=85
│   └─ Prompt 評估門檻：規則層 F1 ≥ 0.9，上傳報告
├─ security
│   ├─ Trivy 掃描原始碼（依賴漏洞、Secret、Dockerfile 設定）
│   ├─ docker build → Trivy 掃描映像檔
│   └─ smoke test：docker compose 起 db＋migrate＋api，確認 /ready 回應正常
└─ publish（只在 main，前兩個 job 都通過才執行）
    └─ amd64＋arm64 映像檔推送到 GHCR，以 commit SHA 標記
```

目前是 Continuous Delivery：產出已測試、已掃描、可直接部署的映像檔；部署到哪台機器保留人工決定。

---

## 專案結構

```text
app/
  main.py          FastAPI routes（只負責 HTTP 與 service 之間的轉換）
  mcp_server.py    FastMCP tools／prompt（同一個 service 層）
  service.py       業務規則：狀態流轉、追蹤規則、統計
  extraction.py    AI 抽取管線：驗證、重試、grounding、混合抽取、降級
  matching.py      技能比對分數、面試題目
  context.py       token 預算、段落優先順序、prompt injection 過濾
  prompts.py       版本化 prompt
  llm.py           LLM client 介面（Ollama 實作、受限輸出用的 schema）
  skills.py        技能字典與別名
  digest.py        給 n8n 的通知文字
  models.py / db.py  SQLAlchemy 2.0 模型與連線
migrations/        Alembic
n8n/workflows/     可匯入的 n8n 工作流
evals/             評估資料集
scripts/run_eval.py
tests/             61 個測試（使用真的 PostgreSQL）
docs/              流程再造說明、面試筆記
```

---

## 限制（面試時要誠實說）

- **單一使用者**：profile 只有一筆資料。要給多人使用，需要在資料表加上 `user_id` 和登入機制。
- **評估資料集小**：只有 8 題，詳見上方說明。
- **不爬取求職網站**：使用者自己貼上職缺內容，避免違反網站的服務條款。
- **Prompt injection 只能降低風險**：目前有三層防護（過濾可疑句子、system prompt 宣告職缺內容是資料、輸出對照原文），但無法保證百分之百擋下。
- **MCP 的 HTTP 模式沒有身分驗證**：預設只監聽 127.0.0.1，主要使用方式是 stdio。
- **沒有監控**：目前只有健康檢查與 log，還沒有 metrics 和告警。
