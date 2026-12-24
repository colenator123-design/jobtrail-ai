# JobTrail AI｜求職投遞追蹤助理

[![CI / CD](https://github.com/colenator123-design/jobtrail-ai/actions/workflows/ci.yml/badge.svg)](https://github.com/colenator123-design/jobtrail-ai/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white)
![FastMCP](https://img.shields.io/badge/FastMCP-4.x-6E56CF)
![n8n](https://img.shields.io/badge/n8n-3.7-EA4B71?logo=n8n&logoColor=white)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL-17-4169E1?logo=postgresql&logoColor=white)
![Ollama](https://img.shields.io/badge/Ollama-qwen3:1.7b-000000?logo=ollama&logoColor=white)

把「看職缺 → 比對技能 → 記錄投遞 → 記得追蹤」這段原本靠 Excel 和記憶的求職流程，改造成 **AI 初步分析＋人工決策＋自動提醒** 的工作流。

<img src="docs/screenshots/06_n8n_intake_execution.png" width="820" alt="n8n 收件工作流實際執行成功">

## 重點

- **流程再造，不只是串 API**：先盤點原本的人工流程，再決定每一步交給人、規則還是 LLM，並定義成效指標（[流程再造說明](docs/process_reengineering.md)）。
- **LLM 的輸出要經過驗證才能存**：JSON Schema 限制輸出格式、驗證失敗就重試、對照職缺原文去掉模型編造的內容、過濾 prompt injection、模型失敗時自動改用規則。
- **用評估資料集改進 Prompt**：技能抽取的 F1 從 0 → 0.64 → 0.98，每一步都有量測，品質門檻也放進 CI。
- **同一套規則，三種入口**：n8n（排程與通知）、REST API、FastMCP（AI Agent）共用同一個 service 層，誰都不能繞過狀態規則。
- **Gmail 回信偵測，隱私優先**：只申請 `gmail.metadata` 權限（讀不到內文），投遞新公司後第一封回信就自動加入追蹤名單，無關的信在 n8n 就丟掉，主旨分類完就不保留（[設定與隱私設計](docs/gmail_setup.md)）。
- **可以部署的工程品質**：PostgreSQL＋Alembic migration、110 個測試（覆蓋率 95%）、Trivy 安全掃描、容器 smoke test，通過後自動發布映像檔到 GHCR。
- **GitOps 部署**：CI 發布映像檔後把新版本寫回 Git，Argo CD 自動部署到 Kubernetes；有人直接改叢集，6 秒內就被改回 Git 的狀態（[GitOps 部署](#gitops-部署argo-cd)）。

## 目錄

- [為什麼做這個](#為什麼做這個)
- [實際運作畫面](#實際運作畫面)
- [系統架構](#系統架構)
- [新手完整教學](docs/beginner_guide.md)
- [AI 管線](#ai-管線不是呼叫一次-llm)
- [Prompt 評估](#用評估資料集驅動-prompt-迭代)
- [快速開始](#快速開始)
- [API](#api)
- [CI/CD](#cicd)
- [GitOps 部署（Argo CD）](#gitops-部署argo-cd)
- [專案結構](#專案結構)
- [目前的限制與下一步](#目前的限制與下一步)

---

## 為什麼做這個

找工作時，每看一個職缺都要花十幾分鐘讀內容、比對自己的技能；投遞之後也常忘記追蹤，或不記得哪家已經面試過。這些步驟大多是重複的，但其中一部分需要理解文字，一部分需要準確的規則，還有一部分（要不要投）只能由人決定。

這個專案把流程拆開處理：

| 交給程式（確定、可測試） | 交給 LLM（需要理解語言） | 交給人 |
|---|---|---|
| 狀態流轉規則（saved → applied → interviewing → offer） | 從職缺抽出必備與加分技能 | 要不要投遞 |
| 追蹤提醒天數（以 Asia/Taipei 日期計算） | 寫職缺摘要 | 要不要接受 offer |
| 技能符合度分數（必備權重 2、加分權重 1） | 依技能缺口產生面試題目 | |
| 統計：回覆率、平均回覆天數、最常缺少的技能 | | |

**設計原則：LLM 負責理解文字，程式負責決定什麼可以存進資料庫。**

這套做法也可以直接套用到企業流程，例如需求單分派、報帳審核、客服工單，對照方式寫在[流程再造說明](docs/process_reengineering.md#5-套用到企業流程)。

---

## 實際運作畫面

截圖都來自本機實際執行（Docker Compose、n8n 3.7.4、PostgreSQL 17、Ollama `qwen3:1.7b`）。職缺使用虛構公司；截圖時 Discord Webhook 以本機 HTTP 接收端代替。全部 20 張截圖和說明在 [docs/screenshots/](docs/screenshots/)。

| 手機填表收職缺 | 通知內容（分數由程式計算，面試題由 LLM 產生） |
|---|---|
| <img src="docs/screenshots/01_n8n_form_mobile.png" width="260"> | <img src="docs/screenshots/15_notification_card.png" width="560"> |

**每日追蹤提醒**：有待辦事項才送出通知

<img src="docs/screenshots/07_n8n_daily_execution.png" width="720">

**更新技能／更新狀態**：兩頁式 n8n 表單，選項由 API 即時產生，不合規則的變更會顯示原因

| 更新技能 | 更新投遞狀態 | 不合法的變更被擋下 |
|---|---|---|
| <img src="docs/screenshots/17_n8n_skills_form.png" width="240"> | <img src="docs/screenshots/18_n8n_status_form.png" width="240"> | <img src="docs/screenshots/19_n8n_status_rejected.png" width="300"> |

**Gmail 回信偵測**：只用 metadata 權限，只轉送追蹤網域或提到投遞中公司的信，自動發現新公司的網域，不保存執行紀錄

<img src="docs/screenshots/16_n8n_gmail_workflow.png" width="720">

**FastMCP**：AI Agent 透過工具查詢和操作，違規的狀態變更會被拒絕

<img src="docs/screenshots/14_mcp_session.png" width="720">

**Prompt 評估**：真模型（混合抽取）對照只用規則

<img src="docs/screenshots/11_eval_results.png" width="720">

**CI/CD**：GitHub Actions 三個 job 全部通過

<img src="docs/screenshots/13_github_actions.png" width="720">

---

## 系統架構

> 第一次接觸後端、資料庫或 Docker？請先看[新手完整教學](docs/beginner_guide.md)。裡面從名詞、分層架構、技術選型、啟動到讀程式順序逐步說明。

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

| 元件 | 負責什麼 | 為什麼這樣設計 |
|---|---|---|
| n8n | 收件、排程、轉送通知 | 只負責「什麼時候觸發、送到哪裡」；規則放在 API，才能寫測試和做 code review |
| FastAPI | 所有業務規則的入口 | n8n 和網頁都透過它存取資料 |
| FastMCP | 給 AI Agent 用的工具 | 和 REST API 共用 service 層，Agent 也不能繞過狀態規則 |
| PostgreSQL | 資料與 n8n 狀態（不同資料庫） | API、MCP server、n8n 會同時寫入；更新狀態時用 `SELECT ... FOR UPDATE` 鎖住資料列 |
| Ollama | 本機 LLM | 不用付 API 費用，職缺資料也不會送到外部服務 |

---

## AI 管線：不是「呼叫一次 LLM」

```text
職缺原文
  │ 1. sanitize：移除「忽略以上指令」這類想操控模型的句子
  │ 2. prepare_jd：依段落分優先順序，在 token 預算內先放「工作內容／條件／加分」，
  │               最後才放「公司介紹／福利」，再還原成原本的順序
  ▼
Ollama（temperature 0、JSON Schema 受限輸出、Prompt 版本 jd-extract-v2）
  │ 3. Pydantic 驗證；失敗時把錯誤訊息回饋給模型重試一次
  │ 4. 清理：拆開「推論框架（如 vLLM、TensorRT 等）」這類清單，略過整句話和「AI」這類籠統詞
  │    grounding：原文找不到的技能、年資、公司名稱一律移除，並記錄警告
  │ 5. 混合抽取：模型漏掉、但字典在需求段落找得到的技能，用規則補上
  │ 6. 模型連不上或兩次輸出都不合格 → 完全改用規則，服務不中斷
  ▼
技能比對（程式計算分數；「A、B 或 C」算一項、會其中一個就符合；溝通等軟實力不計分）→ 面試題（LLM 只收到結構化摘要，related_skill 必須是職缺裡的技能）
  ▼
每次分析都存成一筆 job_analyses：provider、prompt_version、是否降級、警告、token 使用量
```

**上下文管理**用在三個地方：

1. **職缺內容**：依段落優先順序分配 token 預算，需求段落優先放入。
2. **面試題**：產生時只送結構化摘要，不送整份職缺。
3. **MCP 工具**：預設只回傳摘要，職缺原文要另外指定才會附上，而且會截斷。

### 用評估資料集驅動 Prompt 迭代

`evals/jd_cases.json` 有 9 份標註好的職缺，涵蓋中英文、字典外的工具、prompt injection、超長公司介紹，以及一份硬體（IC／韌體）職缺。執行 `scripts/run_eval.py` 會計算技能的 Precision、Recall、F1，以及必備／加分分類正確率和年資正確率。

| 版本 | F1 | Precision | Recall | 發現與修正 |
|---|---|---|---|---|
| v0：Pydantic 預設 schema | 0.00 | — | — | 有預設值的欄位不在 `required` 裡，Ollama 的受限解碼讓模型直接省略技能欄位 |
| v1：所有欄位設為必填 | 0.64 | 0.89 | 0.50 | 1.7B 小模型抓到的技能大多正確，但漏掉一半 |
| v2：混合抽取＋字典外技能正規化 | **0.98** | 0.98 | 0.98 | 模型負責字典外的工具（Power Automate、Airflow），字典負責召回率 |
| 對照組：只用規則 | 0.95 | 0.98 | 0.92 | 字典外的工具一律抓不到 |

模型：`qwen3:1.7b`（本機 Metal），每份職缺平均約 3 秒。

> **關於這組數字**：資料集只有 9 題，而且是和技能字典一起設計的，數字偏樂觀。它的用途是「改 prompt 或換模型時能不能發現退步」，不代表在真實職缺上的準確率。

### 用真實職缺找到的問題

評估資料集原本都是乾淨的範例，所以拿真實的 104 職缺測試時，才發現下面這些問題：

| 問題 | 例子 | 修正 |
|---|---|---|
| 模型把整句話或籠統詞當成技能，對照原文也擋不住（整句話本來就在原文裡） | 「依照使用者需求進行系統設計與開發，並撰寫相關規格文件與單元測試」、「AI」 | Prompt 改為 `jd-extract-v2` 並明確要求只寫具體名稱；程式拆開「如 A、B 等」清單，略過像句子的項目並記錄警告 |
| 「n8n、Make 或 Dify」被當成三項都必備，真正符合的職缺只拿到 41 分 | 「熟悉 FastMCP、FastAPI、Node.js 或 Python」 | 從原文判斷「或／如／等」組成的擇一清單，整組算一項；溝通、流程再造等軟實力改成面試準備提示，不列入分數 |
| 硬體職缺的基礎技能被當成句子丟掉，必備條件被放進加分 | 「資料結構與演算法」「嵌入式硬體開發」被過濾；「熟悉至少一種 ARM based SoC 或 MCU」被模型歸為加分 | 字典補上資料結構、演算法、嵌入式、ARM、SoC、MCU、EDA 等；短的中文「A與B」拆成兩項；字典技能所在的段落（條件要求／加分條件）優先於模型的分類。這份職缺的 F1 從 0.375 提升到 1.0，並加入評估資料集 |

修正後 G104 從 41 分變成 80 分，剩下缺少的「上下文管理」確實是個人技能檔案沒有填。每次修正後都重跑評估資料集確認沒有退步：目前 9 題的 F1 是規則 0.957、模型 0.986，必備／加分分類全對。

CI 環境跑不了本機模型，所以 CI 的門檻是「規則層 F1 ≥ 0.9」，用來防止字典或段落判斷被改壞；真模型評估在本機執行。

---

## 快速開始

**需要先安裝**：Docker、[uv](https://docs.astral.sh/uv/)；Ollama 可以不裝，沒有模型時會自動改用規則。

### 1. 啟動（Docker Compose）

```bash
cp .env.example .env          # 填入 POSTGRES_PASSWORD、DISCORD_WEBHOOK_URL
ollama pull qwen3:1.7b        # 可省略
docker compose up -d --build
```

| 服務 | 網址 |
|---|---|
| API 文件（Swagger） | http://localhost:8000/docs |
| n8n | http://localhost:5678 |

`migrate` 是一次性的容器，執行 `alembic upgrade head` 成功後，API 才會啟動。

### 2. 匯入 n8n 工作流

```bash
docker compose exec n8n n8n import:workflow --separate --input=/workflows
# 啟用（n8n 3.x 稱為 publish）
for id in jobtrailIntake01 jobtrailDaily002 jobtrailWeekly03 jobtrailSkill005 jobtrailStatus06; do
  docker compose exec n8n n8n publish:workflow --id=$id
done
docker compose restart n8n
```

| 工作流 | 觸發 | 動作 |
|---|---|---|
| `01_job_intake` | n8n 表單（手機也能填） | `POST /api/jobs` → `GET /api/jobs/{id}/card` → Discord |
| `02_daily_followups` | 每天 09:00 | `GET /api/digest/daily` → 有待辦才發送 |
| `03_weekly_report` | 每週一 09:30 | `GET /api/digest/weekly` → Discord |
| `04_gmail_replies` | 每 2 小時的 :45（連接 Google 後才能啟用） | Gmail 只讀標頭 → 只留追蹤網域或提到投遞中公司的信 → `POST /api/email/receipts`（新公司網域自動加入追蹤） → 有新信才發送 |
| `05_update_skills` | n8n 表單 | `GET /api/profile` → 第 2 頁列出目前技能（勾選刪除、輸入新增）→ `PATCH /api/profile/skills` → 顯示分數變化 |
| `06_update_status` | n8n 表單 | `GET /api/jobs` → 第 2 頁列出進行中的職缺 → `POST /api/jobs/{id}/status` → 顯示結果或被擋下的原因 |

- 工作流 JSON 有固定的 ID，重複匯入只會更新，不會產生重複的工作流。
- 工作流透過 `$env` 讀取 `JOBTRAIL_API_URL`、`JOBTRAIL_API_KEY`、`DISCORD_WEBHOOK_URL`。
- 表單網址（ID 固定，重新匯入不會變）：
  - 新增職缺：`http://localhost:5678/form/38d98104-bb0a-532e-90a3-9f4a3477ec19`
  - 更新技能：`http://localhost:5678/form/90b3d5ae-085e-52e1-a70c-d7b5222cfcfd`
  - 更新投遞狀態：`http://localhost:5678/form/b8ba8c1f-31db-5eea-ad62-75fa9fd24c56`
- 更新技能和狀態的表單是兩頁式：第 2 頁的選項由 API 即時產生，API 拒絕時（例如狀態機回傳 409）會把原因顯示在結果頁，不會默默失敗。
- 每日、每週和 Gmail 工作流另外有「手動執行」節點，方便在介面上測試。
- Gmail 工作流需要先連接 Google 帳號才能啟用，步驟見 [Gmail 設定與隱私設計](docs/gmail_setup.md)。
- CI 會檢查節點之間的連線，以及工作流呼叫的 API 路徑都存在於 OpenAPI 文件中。

### 3. 連接 Claude（MCP）

Claude Code：專案根目錄已經有 [`.mcp.json`](.mcp.json)，打開這個資料夾開始新對話時，允許 `jobtrail` MCP 伺服器即可。設定檔裡沒有密碼：資料庫連線預設是本機的 `localhost:5432`，可以用 `JOBTRAIL_DATABASE_URL` 環境變數覆寫。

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

連上之後可以這樣問：「我今天該追蹤哪些公司？」「把 #3 改成面試中，備註一面在週五」「用 interview_prep 幫我模擬 #5 的面試」。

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
uv run pytest --cov=app                               # 使用 PostgreSQL 的 jobtrail_test 資料庫
uv run python scripts/run_eval.py --provider ollama   # 真模型評估
```

---

## API

| 方法 | 路徑 | 說明 |
|---|---|---|
| GET | `/health`、`/ready` | 存活檢查／資料庫就緒檢查（不需要 API Key） |
| GET, PUT | `/api/profile` | 個人技能與年資 |
| PATCH | `/api/profile/skills` | 只送要新增／刪除的技能，並用上次的抽取結果重新計分所有職缺（不呼叫模型） |
| POST | `/api/jobs` | 收錄職缺，預設會立即分析 |
| GET | `/api/jobs?status=applied` | 清單 |
| GET, DELETE | `/api/jobs/{id}` | 細節（含時間軸）／刪除 |
| POST | `/api/jobs/{id}/analyze` | 更新個人技能或 prompt 後重新分析 |
| POST | `/api/jobs/{id}/status` | 狀態流轉，不合法時回傳 409 |
| POST | `/api/jobs/{id}/notes` | 備註或追蹤紀錄（會重新計算追蹤天數） |
| GET | `/api/jobs/{id}/card` | 新職缺通知文字 |
| GET | `/api/followups/due` | 今日待追蹤 |
| GET | `/api/digest/daily`、`/api/digest/weekly` | 給 n8n 轉送的訊息 |
| GET | `/api/stats` | 流程成效指標 |
| GET, PUT | `/api/email/watch` | 要追蹤來信的公司網域（拒絕個人信箱、求職平台和招募系統網域）；GET 另外回傳進行中職缺的公司關鍵字，給 n8n 認信 |
| POST | `/api/email/receipts` | n8n 送來追蹤網域或提到投遞中公司的信；公司自己的網域會自動加入追蹤；主旨只用來分類和比對職稱，不會儲存 |

設定 `JOBTRAIL_API_KEY` 後，所有 `/api/*` 請求都必須帶 `X-API-Key`，比對使用 constant-time compare。

---

## CI/CD

```text
push / pull request
├─ test（PostgreSQL 17 service container）
│   ├─ ruff check、ruff format --check
│   ├─ alembic upgrade → alembic check（模型與 migration 一致）→ downgrade base → upgrade（可回滾）
│   ├─ pytest --cov-fail-under=85
│   ├─ Prompt 評估門檻：規則層 F1 ≥ 0.9，上傳報告
│   └─ Kubernetes 設定：kustomize 渲染＋kubeconform 驗證 schema
├─ security
│   ├─ Trivy 掃描原始碼（依賴漏洞、Secret、Dockerfile 設定）
│   ├─ docker build → Trivy 掃描映像檔
│   └─ smoke test：docker compose 起 db＋migrate＋api，實際建立一筆職缺並檢查週報
├─ publish（只在 main，前兩個 job 都通過才執行）
│   └─ amd64＋arm64 映像檔推送到 GHCR，以 commit SHA 標記
└─ deploy（publish 之後）
    └─ 把 deploy/k8s/overlays/local 的映像檔版本改成這個 SHA，提交回 main → Argo CD 自動部署
```

部署本身就是一個 Git commit：要看現在跑哪個版本、誰在什麼時候部署的，看 Git 紀錄就知道；要回滾，revert 那個 commit 就好。

Trivy 門檻有實際擋下過問題：一個間接依賴（fastmcp → email-validator → dnspython）有 HIGH 等級漏洞。原因是專案宣告支援 Python 3.10，修正版卻不支援 3.10，lockfile 只好保留舊版。把最低版本改成實際使用的 3.12 後就解決了。

---

## GitOps 部署（Argo CD）

<img src="docs/screenshots/20_argocd_app_tree.png" width="820" alt="Argo CD 顯示 jobtrail 已同步到 main 的部署 commit">

Git 是「系統應該長什麼樣子」的唯一依據，Argo CD 負責讓 Kubernetes 一直跟 Git 一致：

```text
git push → CI 測試、掃描 → 發布映像檔 ghcr.io/…:<sha>
        → CI 提交 "deploy: jobtrail-ai <sha>"（改 deploy/k8s/overlays/local）
        → Argo CD 發現 Git 變了 → PostgreSQL（wave -1）→ migration hook（wave 0）→ API（wave 1）
```

| 實際驗證過的事 | 結果 |
|---|---|
| push 程式後，不碰叢集，等新版本上線 | CI 提交部署 commit 後約 3 分鐘，Argo CD 自動換上新映像檔（預設每 3 分鐘檢查 Git） |
| 直接在叢集把 API 副本數改成 0，模擬繞過 Git 的手動修改 | 6 秒後被改回 1，叢集又跟 Git 一致 |
| 部署順序 | migration 在資料庫健康之後、新版 API 啟動之前執行，一次就成功 |

設計重點：

- **只部署不可變的版本**：overlay 寫死 commit SHA，不用會變動的 `main` 標籤，所以 Git 紀錄就是部署紀錄。
- **祕密不進 Git**：資料庫密碼由 `scripts/gitops_up.sh` 在叢集裡產生；CI 也會檢查 `deploy/` 裡沒有 `Secret`。
- **容器都是最小權限**：非 root、唯讀檔案系統、移除所有 Linux capabilities，Trivy 掃描設定檔沒有 HIGH 以上的問題。
- **`prune` 和 `selfHeal` 都打開**：從 Git 刪掉的資源會從叢集刪除，手動改的設定會被改回來。

在本機跑起來（需要 Docker、kind、kubectl；會建立獨立的 `jobtrail` 叢集，不影響 Docker Compose）：

```bash
./scripts/gitops_up.sh     # 建立 kind 叢集、安裝 Argo CD v3.6.7、註冊 Application
./scripts/gitops_down.sh   # 刪除叢集
```

腳本最後會印出打開 Argo CD 介面和叢集裡 API 的指令。Docker Compose 仍然是日常開發和 n8n 使用的環境；叢集是模擬正式環境的部署目標。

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
  email_inbox.py   Gmail 回信：網域白名單、自動發現公司網域、主旨分類、依職稱對應職缺、去重（不存主旨）
  models.py / db.py  SQLAlchemy 2.0 模型與連線
migrations/        Alembic
n8n/workflows/     可匯入的 n8n 工作流
evals/             評估資料集
scripts/run_eval.py
deploy/k8s/        Kubernetes 設定（Kustomize：PostgreSQL、migration、API）
deploy/argocd/     Argo CD Application（自動同步、自動修復）
scripts/gitops_up.sh  本機 kind 叢集＋Argo CD
tests/             110 個測試（使用真的 PostgreSQL）
docs/              流程再造說明、新手教學、Gmail 設定與隱私設計、截圖
```

---

## 目前的限制與下一步

| 限制 | 下一步 |
|---|---|
| 單一使用者，profile 只有一筆 | 資料表加上 `user_id` 和登入機制 |
| 評估資料集只有 9 題，大多是乾淨的範例（真實職缺測出的問題見上方） | 收集 30–50 份真實職缺重新標註，加入評估資料集 |
| 不爬取求職網站，由使用者貼上職缺內容 | 維持這個做法，避免違反網站的服務條款；可以加瀏覽器擴充功能一鍵送出 |
| Prompt injection 只能降低風險：目前三層防護（過濾可疑句子、system prompt 宣告職缺內容是資料、輸出對照原文） | 增加攻擊測試資料集 |
| Gmail 偵測每次只看最新 25 封，主旨用關鍵字分類 | 用本機 LLM 分類主旨，並加入評估資料集 |
| MCP 的 HTTP 模式沒有身分驗證，預設只監聽 127.0.0.1 | 加上 token 驗證後再開放 Dify 等外部平台連線 |
| 只有健康檢查與 log | 加上 Prometheus metrics、AI 降級率告警 |
| GitOps 叢集的資料庫密碼由啟動腳本產生，沒有放進 Git；n8n 仍在 Docker Compose | 改用 Sealed Secrets 或 External Secrets，把 n8n 也搬進叢集 |
| 1.7B 模型產生的面試題偶爾有錯字 | 評估換成 4B 模型的品質與速度 |
