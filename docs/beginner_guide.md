# JobTrail AI 新手完整架構與實作教學

這份文件的目標不是只教你複製指令，而是讓你最後能回答三個問題：

1. 這個系統解決什麼問題？
2. 一筆職缺送進來後，資料經過哪些程式？
3. 為什麼使用這些技術，而不是其他工具？

不需要先懂後端或 AI。建議先完整讀完「全貌」和「技術選型」，再照實作教學操作。

---

## 1. 先用一句話理解專案

JobTrail AI 是一個「求職投遞追蹤後端」：使用者貼上職缺內容，系統抽取技能、和個人技能比對、保存投遞狀態，之後自動提醒追蹤並產生統計。

它刻意把責任分成三種：

| 工作 | 負責者 | 原因 |
|---|---|---|
| 理解職缺文字、產生面試題 | LLM | 文字表達不固定，需要語意理解 |
| 計算分數、限制狀態、追蹤天數 | 一般程式 | 規則明確，結果必須穩定且可測試 |
| 決定要不要投、是否接受 offer | 使用者 | 這是人的價值判斷，不能交給 AI |

最重要的設計原則是：**AI 提供資訊，程式執行規則，人做最後決定。**

---

## 2. 系統全貌

### 2.1 從使用者角度看

```mermaid
flowchart LR
    U[使用者] -->|填表| N[n8n]
    U -->|對話| A[AI Agent]
    N -->|HTTP| API[FastAPI]
    A -->|MCP tool| MCP[FastMCP]
    API --> S[Service 業務邏輯]
    MCP --> S
    S --> L[職缺分析管線]
    L --> O[Ollama 本機模型]
    S --> D[(PostgreSQL)]
    N --> C[Discord 通知]
```

- n8n 是表單、排程和通知入口。
- FastAPI 是一般程式使用的 HTTP 入口。
- FastMCP 是 AI Agent 使用的工具入口。
- Service 層只有一份業務規則，兩種入口都必須經過它。
- PostgreSQL 保存職缺、分析紀錄與狀態時間軸。
- Ollama 在本機執行語言模型；無法使用時，系統仍能用規則運作。

### 2.2 從程式碼角度看

```text
輸入層                 業務層                 基礎設施層
──────────────────    ──────────────────    ──────────────────
app/main.py       ─┐
  REST API          ├─> app/service.py ─────> app/models.py / db.py ─> PostgreSQL
app/mcp_server.py ─┘       │
  Agent tools               ├─> extraction.py ─> llm.py ────────────> Ollama
                            ├─> matching.py
                            ├─> digest.py
                            └─> email_inbox.py

n8n/workflows/*.json ─────> REST API ───────> Discord / Gmail metadata
```

這種設計叫做「分層架構」。每一層只做自己的事：

- 輸入層負責接收與回傳資料，不決定核心規則。
- 業務層負責「哪些行為允許、結果怎麼計算」。
- 基礎設施層負責資料庫、模型和外部服務。

好處是更容易測試和替換。例如未來把 Discord 換成 LINE，不需要修改技能比對規則。

---

## 3. 一筆職缺如何走完整個系統

假設使用者在 n8n 表單貼上一份職缺：

```mermaid
sequenceDiagram
    participant U as 使用者
    participant N as n8n
    participant API as FastAPI main.py
    participant S as service.py
    participant E as extraction.py
    participant L as Ollama
    participant DB as PostgreSQL
    participant D as Discord

    U->>N: 填寫公司、職稱、職缺內容
    N->>API: POST /api/jobs
    API->>API: Pydantic 驗證輸入
    API->>S: create_job()
    S->>DB: 建立 Job 與 created event
    S->>E: analyze_job() / extract_job()
    E->>E: 過濾可疑指令、配置 token 預算
    E->>L: 職缺文字 + JSON Schema
    L-->>E: 結構化 JSON
    E->>E: 驗證、grounding、規則補漏
    S->>S: 計算技能符合度與面試題
    S->>DB: 儲存 JobAnalysis
    S-->>API: Job 結果
    API-->>N: JSON
    N->>API: GET /api/jobs/{id}/card
    API-->>N: 可直接發送的通知文字
    N->>D: Webhook 通知
```

對照程式碼時，依序看這些函式：

1. `app/main.py` 的 `create_job()` route。
2. `app/service.py` 的 `create_job()` 與 `analyze_job()`。
3. `app/extraction.py` 的 `extract_job()`。
4. `app/matching.py` 的 `compute_gap()`。
5. `app/digest.py` 的 `job_card()`。

---

## 4. 為什麼選這些技術

### 4.1 Python 3.12

選用原因：

- FastAPI、Pydantic、SQLAlchemy 和 AI 生態成熟。
- 語法相對好讀，適合快速把概念做成可展示的作品。
- 型別提示能讓編輯器和測試提早發現錯誤。

沒有選 Node.js 並不是因為它不好；如果團隊主要使用 TypeScript，Node.js 也很合理。本專案偏 AI 資料處理，Python 的整合成本較低。

### 4.2 FastAPI

FastAPI 是 Web API 框架，負責把 HTTP 請求轉成 Python 函式呼叫。

選用原因：

- 根據 Python 型別自動驗證資料。
- 自動產生 Swagger 文件 `/docs`，新手可以直接在瀏覽器測試。
- 和 Pydantic 整合良好。
- 效能足以應付個人求職工具。

替代方案：Flask 比較自由但需要自己組合較多功能；Django 內建功能很多，但對這個小型 API 顯得較重。

### 4.3 Pydantic

Pydantic 定義「資料應該長什麼樣」。例如職缺內容至少 20 字、網址必須有效、年資不能是負數。錯誤資料會在進入業務邏輯前被拒絕。

它也驗證 LLM 的 JSON 輸出。這很重要，因為模型輸出不是可信資料。

### 4.4 PostgreSQL

選用原因：

- API、MCP 與 n8n 可能同時讀寫資料。
- 支援 transaction 和 row lock，能避免同一筆職缺被同時更新而互相覆蓋。
- JSONB 適合保存結構可能持續調整的 AI 分析結果。
- 是業界常見資料庫，求職作品更能展示實務能力。

SQLite 很適合單機原型，但同時寫入與正式遷移的能力較有限。這個專案從一開始就有多個服務，因此使用 PostgreSQL。

### 4.5 SQLAlchemy 2.0

SQLAlchemy 是 ORM。ORM 讓 Python 類別 `Job` 對應到資料表 `jobs`，平常不必手寫每一段 SQL，同時仍可使用 transaction、index 和 row lock 等資料庫功能。

選用它是為了集中管理資料模型並增加可測試性。代價是仍然必須理解基本 SQL；ORM 不是「不用學資料庫」。

### 4.6 Alembic

Alembic 管理資料庫結構版本。例如新增欄位時，不是手動進資料庫修改，而是建立 migration：

```text
0001_initial_schema.py
        ↓
0002_email_watch_and_receipts.py
```

這讓本機、測試環境和未來部署環境可以得到一致的資料表，也能回滾錯誤變更。

### 4.7 n8n

n8n 是工作流自動化工具，負責：

- 提供手機可用的收件表單。
- 每天與每週定時呼叫 API。
- 把結果轉送到 Discord。
- 以最小 Gmail 權限檢查回信 metadata。

業務規則不寫在 n8n 節點中，因為節點內的邏輯較難測試、review 和重用。n8n 只決定「何時呼叫、結果送去哪裡」。

### 4.8 Ollama 與 qwen3:1.7b

Ollama 讓模型在本機執行。選用原因：

- 職缺內容不必送到第三方 AI API。
- 個人開發不需要支付每次請求費用。
- 可要求模型依 JSON Schema 輸出。
- 1.7B 模型體積較小，適合本機展示。

取捨是小模型容易漏掉技能，因此專案採用「LLM 理解字典外詞彙＋規則補足已知技能」的混合方法。模型無法使用時則完全降級成規則，不讓整個服務故障。

### 4.9 FastMCP

REST API 適合 n8n 或前端等一般程式；MCP 則讓 AI Agent 看懂有哪些工具、參數是什麼，並自行選擇呼叫。

兩者都呼叫 `service.py`，所以 Agent 不能跳過狀態規則。這比讓 Agent 直接連資料庫安全。

### 4.10 Docker Compose

Docker 把 API、PostgreSQL 和 n8n 的環境固定下來；Compose 一次管理多個容器。其他人不需要逐一安裝相同版本的 PostgreSQL 和 n8n，也比較容易重現 Demo。

Ollama 留在 Mac 主機執行，才能直接使用 Metal GPU；容器透過 `host.docker.internal` 呼叫它。

### 4.11 uv、pytest、Ruff 與 GitHub Actions

| 工具 | 用途 | 選用原因 |
|---|---|---|
| uv | 安裝 Python 與鎖定依賴 | 速度快，`uv.lock` 讓每個環境使用一致版本 |
| pytest | 自動化測試 | 語法簡潔，fixture 適合建立測試資料 |
| Ruff | lint 與格式檢查 | 一個快速工具完成多項靜態檢查 |
| GitHub Actions | CI/CD | 每次 push 自動執行測試、安全掃描與映像建置 |
| Trivy | 弱點與 Secret 掃描 | 防止已知高風險依賴或秘密被提交 |

---

## 5. 資料庫設計

```mermaid
erDiagram
    PROFILE {
        int id PK
        jsonb skills
        int years_experience
    }
    JOBS {
        int id PK
        string company
        string title
        text jd_text
        string status
        datetime applied_at
        datetime last_activity_at
    }
    JOB_ANALYSES {
        int id PK
        int job_id FK
        jsonb extraction
        jsonb gap
        jsonb interview_prep
        string provider
        bool fallback_used
    }
    JOB_EVENTS {
        int id PK
        int job_id FK
        string kind
        string from_status
        string to_status
        text note
    }
    EMAIL_WATCH {
        string domain PK
        string company_keyword
    }
    EMAIL_RECEIPTS {
        string id_hash PK
        int job_id FK
        string from_domain
        string category
    }

    JOBS ||--o{ JOB_ANALYSES : has
    JOBS ||--o{ JOB_EVENTS : has
    JOBS o|--o{ EMAIL_RECEIPTS : matches
```

為什麼分析結果不直接放在 `jobs`？因為同一職缺可以重新分析。保留多筆 `job_analyses`，才能比較模型或 Prompt 改版前後的結果，也能追溯當時使用的 provider 與 prompt version。

為什麼需要 `job_events`？只保存目前狀態會失去歷史。Event timeline 可以回答「何時投遞、何時進入面試、多久後收到回覆」。

### 狀態機

```mermaid
stateDiagram-v2
    [*] --> saved
    saved --> applied
    saved --> withdrawn
    applied --> interviewing
    applied --> offer
    applied --> rejected
    applied --> withdrawn
    interviewing --> interviewing
    interviewing --> offer
    interviewing --> rejected
    interviewing --> withdrawn
    offer --> withdrawn
```

例如 `saved → offer` 會被拒絕。這些規則在 `app/service.py` 的 `TRANSITIONS`，API 和 MCP 共用同一份規則。

---

## 6. 從零啟動專案

### 6.1 需要的工具

- Git：取得與管理程式碼。
- Docker Desktop：執行 PostgreSQL、API 和 n8n。
- uv：安裝 Python 套件並執行開發指令。
- Ollama：選配；不安裝時可以使用純規則模式。

先在終端機進入專案資料夾（clone 下來的位置）：

```bash
git clone https://github.com/colenator123-design/jobtrail-ai.git
cd jobtrail-ai
```

確認工具：

```bash
docker --version
docker compose version
uv --version
```

### 6.2 建立環境設定

```bash
cp .env.example .env
```

> ⚠️ 這兩個情況**不要**照做：
> - **已經有 `.env`**：`cp` 會直接覆蓋，裡面的 Discord Webhook 等設定會不見。改成手動加入缺少的那幾行。
> - **已經用 `docker compose up` 啟動過**：資料庫建立時就用了當時的密碼（沒設定時是 `jobtrail`）。之後才改 `POSTGRES_PASSWORD`，API 和 n8n 會因為密碼不符而連不上，見第 11 節「連不到 PostgreSQL」。

第一次安裝時，打開 `.env`，至少修改密碼與 API Key：

```dotenv
POSTGRES_PASSWORD=請換成一組本機密碼
JOBTRAIL_API_KEY=請換成一串隨機字串
DISCORD_WEBHOOK_URL=
```

`.env` 已被 `.gitignore` 排除，不要把真實密碼提交到 Git。

第一次學習時可以先把模型切成規則模式，減少變因：

```dotenv
JOBTRAIL_LLM_PROVIDER=rules
```

### 6.3 啟動服務

先開啟 Docker Desktop，再執行：

```bash
docker compose up -d --build
```

查看服務狀態：

```bash
docker compose ps
```

預期會看到：

- `db`：healthy。
- `migrate`：執行成功後 exited (0)，這是正常的。
- `api`：healthy。
- `n8n`：running。

測試 API：

```bash
curl http://localhost:8000/health
curl http://localhost:8000/ready
```

然後打開：

- Swagger API 文件：<http://localhost:8000/docs>
- n8n：<http://localhost:5678>

### 6.4 用 Swagger 完成第一筆資料

Swagger 是新手最好用的 API 操作介面。

1. 打開 `/docs`。
2. 先執行 `PUT /api/profile`，填入自己的技能。
3. 再執行 `POST /api/jobs`，貼上測試職缺。
4. 執行 `GET /api/jobs/{job_id}` 查看分析與 timeline。
5. 執行 `POST /api/jobs/{job_id}/status`，把 `saved` 改成 `applied`。
6. 執行 `GET /api/stats` 查看統計。

如果設定了 `JOBTRAIL_API_KEY`，在 Swagger 目前需於請求加入 `X-API-Key`；也可以先用 curl 測試：

```bash
curl -X PUT http://localhost:8000/api/profile \
  -H 'Content-Type: application/json' \
  -H 'X-API-Key: 你的_API_Key' \
  -d '{"display_name":"我","skills":["Python","FastAPI","PostgreSQL"],"years_experience":1}'
```

建立一筆職缺：

```bash
curl -X POST http://localhost:8000/api/jobs \
  -H 'Content-Type: application/json' \
  -H 'X-API-Key: 你的_API_Key' \
  -d '{"company":"範例公司","title":"Backend Engineer","jd_text":"工作條件：熟悉 Python、FastAPI 與 PostgreSQL，具備一年以上後端開發經驗。加分條件：熟悉 Docker 與 n8n。","source":"manual","status":"saved"}'
```

### 6.5 啟用本機 LLM

先確認 Ollama 已啟動：

```bash
ollama pull qwen3:1.7b
ollama list
```

把 `.env` 改成：

```dotenv
JOBTRAIL_LLM_PROVIDER=ollama
OLLAMA_MODEL=qwen3:1.7b
```

重建 API：

```bash
docker compose up -d --build api
```

建立新職缺後，回傳結果中的 `provider` 應是 `ollama:qwen3:1.7b`。若 Ollama 無法連線，`fallback_used` 會是 `true`，系統改用規則分析。

### 6.6 匯入 n8n 工作流

```bash
docker compose exec n8n n8n import:workflow --separate --input=/workflows
```

接著進入 n8n 介面，先手動測試 `JobTrail｜職缺收件與 AI 分析`，確認 API 成功後再發布排程工作流。`JobTrail｜Gmail 回信偵測` 需要先連接 Google 帳號，步驟見 [Gmail 設定與隱私設計](gmail_setup.md)。完整工作流列表與固定 ID 請看主 [README](../README.md#2-匯入-n8n-工作流)。

日常操作不需要打開 Swagger：`JobTrail｜更新技能（表單）` 可以勾選刪除、輸入新增技能，送出後所有職缺會自動重新計分；`JobTrail｜更新投遞狀態（表單）` 可以選職缺和新狀態，不合規則的變更會在結果頁顯示原因。三個表單的網址都列在主 README。

### 6.7 連接 Claude Code（MCP）

專案根目錄的 `.mcp.json` 已經設定好 MCP 伺服器。用 VS Code（或終端機的 Claude Code）打開這個資料夾、開始新的對話時，Claude Code 會詢問是否信任 `jobtrail` 這個 MCP 伺服器，允許後就能直接說：

- 「我今天該追蹤哪些公司？」
- 「把 #6 改成面試中，備註是收到面試邀約」

前提是資料庫已經用 `docker compose up -d` 啟動。MCP 伺服器在你的電腦上執行，透過 `localhost:5432` 連到 Docker 裡的 PostgreSQL；如果改過資料庫密碼，要先設定 `JOBTRAIL_DATABASE_URL` 環境變數。

### 6.8 GitOps 部署（選配）

這一步模擬「正式環境」：程式推上 GitHub 之後，由 Argo CD 自動部署到 Kubernetes。日常使用不需要做。

```bash
./scripts/gitops_up.sh
```

腳本會建立一個叫 `jobtrail` 的 kind 叢集、安裝 Argo CD、在叢集裡產生資料庫密碼，最後印出打開 Argo CD 介面的指令。之後你每次 push 到 main：

1. GitHub Actions 測試通過後發布新的映像檔。
2. CI 自動提交一個 `deploy: jobtrail-ai <sha>` commit，修改 `deploy/k8s/overlays/local/kustomization.yaml` 的版本。
3. Argo CD 約 3 分鐘內發現 Git 變了，自動部署新版本。

因為 CI 會自己提交 commit，**下次 push 之前要先 `git pull --rebase`**，不然會因為本機落後而推不上去。

叢集大約占用 2 GB 記憶體，不用的時候可以刪掉：

```bash
./scripts/gitops_down.sh
```

### 6.9 停止與重新啟動

停止容器但保留資料：

```bash
docker compose down
```

重新啟動：

```bash
docker compose up -d
```

`docker compose down -v` 會刪除 PostgreSQL 和 n8n 的 volume，也就是刪除資料。除非確定要重置，否則不要加 `-v`。

---

## 7. 本機開發工作流程

容器適合完整 Demo；開發程式時可以只讓資料庫跑在 Docker，API 跑在本機，修改後比較快看到結果。

```bash
docker compose up -d db
uv sync
export JOBTRAIL_DATABASE_URL='postgresql+psycopg://jobtrail:你的資料庫密碼@localhost:5432/jobtrail'
export JOBTRAIL_TEST_DATABASE_URL='postgresql+psycopg://jobtrail:你的資料庫密碼@localhost:5432/jobtrail_test'
uv run alembic upgrade head
uv run uvicorn app.main:app --reload
```

`--reload` 代表 Python 檔案變更後自動重啟 API。
這兩個 URL 的密碼要和 `.env` 的 `POSTGRES_PASSWORD` 相同；若密碼含有 `@`、`:` 等 URL 特殊字元，必須先做 URL encoding。第一次練習可先使用只含英文字母與數字的本機密碼。

常用檢查：

```bash
uv run ruff check .
uv run ruff format --check .
uv run pytest
uv run pytest --cov=app
```

評估抽取品質：

```bash
uv run python scripts/run_eval.py --provider rules
uv run python scripts/run_eval.py --provider ollama
```

第一個測試固定規則；第二個真的呼叫本機模型，速度和結果會受電腦與模型影響。

---

## 8. 新手讀程式的順序

不要從第一個檔案逐行讀到最後。用一條使用者流程帶著讀：

### 第 1 階段：先懂 API 與資料

1. `app/schemas.py`：看輸入和輸出的資料形狀。
2. `app/main.py`：看有哪些 API 路徑。
3. `app/models.py`：看資料如何存進 PostgreSQL。
4. `migrations/versions/`：看資料表如何實際建立。

完成標準：你能說明 `JobCreate`、`Job`、`JobOut` 三者的差別。

### 第 2 階段：理解業務規則

1. `app/service.py`：狀態機、追蹤、統計。
2. `app/matching.py`：技能符合度。
3. `app/time_utils.py`：台北時區與天數。
4. `app/digest.py`：通知內容。

完成標準：你能解釋為什麼 `saved` 不能直接變成 `offer`，以及追蹤提醒如何判斷到期。

### 第 3 階段：理解 AI 管線

1. `app/context.py`：清理輸入與 token 預算。
2. `app/prompts.py`：模型收到的指令。
3. `app/llm.py`：模型介面與 Ollama 實作。
4. `app/extraction.py`：驗證、重試、grounding、規則降級。
5. `app/skills.py`：技能字典與別名。

完成標準：你能畫出「模型輸出 → Pydantic 驗證 → grounding → 規則補漏 → 儲存」流程。

### 第 4 階段：理解整合與交付

1. `app/mcp_server.py`：AI Agent 工具。
2. `n8n/workflows/`：排程與通知。
3. `compose.yaml`：所有服務如何連接。
4. `.github/workflows/ci.yml`：自動測試與發布。

完成標準：你能說明 REST 和 MCP 為什麼共用 Service 層，以及 CI 失敗時為什麼不應發布映像檔。

---

## 9. 如何安全地新增一個功能

以「替職缺新增優先度 priority」為例：

1. **先定義需求**：允許 `low / medium / high`，預設 `medium`。
2. **修改 schema**：在輸入與輸出型別加入 priority。
3. **修改 model**：在 `Job` 加入資料庫欄位。
4. **建立 migration**：用 Alembic 產生並檢查遷移。
5. **修改 service**：建立與更新職缺時處理 priority。
6. **修改 API 或 MCP**：只做輸入輸出轉換。
7. **先寫測試再跑完整測試**。
8. **更新 README 或 API 範例**。

常用 migration 指令：

```bash
uv run alembic revision --autogenerate -m "add job priority"
uv run alembic upgrade head
uv run alembic check
```

自動產生的 migration 必須人工閱讀，特別確認欄位預設值、nullable、index 和 downgrade。

---

## 10. 推薦的新手練習路線

每次只做一個小改動並加測試：

1. 修改 `JOBTRAIL_FOLLOWUP_DAYS_APPLIED`，觀察提醒規則。
2. 在技能字典新增一個技能別名，補一個 extraction 測試。
3. 在週報增加「收藏中的職缺數」。
4. 替 `GET /api/jobs` 增加公司名稱篩選。
5. 新增 priority 欄位與 migration。
6. 新增一個 n8n 工作流，把每日提醒送到另一個通知服務。

每題完成後都問自己：

- 規則應該放在哪一層？
- 錯誤輸入會在哪裡被擋住？
- 資料庫需要 migration 嗎？
- 哪個測試能證明功能真的完成？

---

## 11. 常見問題與除錯

### API 起不來

```bash
docker compose ps
docker compose logs api
docker compose logs migrate
docker compose logs db
```

先看 `migrate` 是否成功，再看資料庫是否 healthy。API 會等 migration 完成才啟動。

### 連不到 PostgreSQL

確認 5432 沒被另一套 PostgreSQL 使用：

```bash
lsof -nP -iTCP:5432 -sTCP:LISTEN
```

也要確認 `.env` 的密碼與既有 volume 中建立資料庫時使用的密碼一致。修改 `.env` 不會自動修改已存在資料庫的帳號密碼。

### n8n 呼叫 API 得到 401

代表 API Key 不一致。確認 `.env` 的 `JOBTRAIL_API_KEY`，然後重新建立容器：

```bash
docker compose up -d --force-recreate api n8n
```

### 分析結果一直使用 rules

檢查：

```bash
ollama list
curl http://localhost:11434/api/tags
docker compose logs api
```

容器內應使用 `http://host.docker.internal:11434`，本機直接執行 API 時則使用 `http://localhost:11434`。

### 測試破壞正式開發資料嗎？

測試使用 `JOBTRAIL_TEST_DATABASE_URL` 指定的測試資料庫，測試設定會拒絕明顯不是測試資料庫的名稱。仍應確認環境變數指向 `jobtrail_test`，不要用正式資料庫跑測試。

### 修改 model 後 `alembic check` 失敗

這通常不是程式壞掉，而是提醒你「Python model 已變更，但 migration 尚未建立」。產生 migration、閱讀內容、升級後再檢查。

---

## 12. 面試時怎麼介紹架構

### 30 秒版本

> JobTrail AI 把職缺分析與投遞追蹤整合成一個工作流。n8n 負責表單、排程與通知，FastAPI 和 FastMCP 是兩種入口，但共用同一個 Service 層與 PostgreSQL。LLM 只做非結構化文字理解，輸出必須經過 schema 驗證、原文 grounding 和規則補漏；分數、狀態機與提醒則由可測試的程式決定。模型失效時會降級成規則，所以主要流程仍可運作。

### 被問「最重要的技術決策」

可以回答：

1. **規則和 LLM 分工**：需要一致性的判斷不交給模型。
2. **共用 Service 層**：REST、MCP 和自動化不會各自實作一套規則。
3. **保留分析歷史**：能追蹤 provider、prompt 版本與降級情況。
4. **可量測的 AI 品質**：用標註資料集與 F1，而不是只看幾個漂亮 Demo。
5. **承認限制**：目前單使用者、資料集小、MCP HTTP 尚未做遠端驗證。

不要背技術名詞；用「遇到什麼問題 → 為什麼這樣設計 → 如何驗證」來回答。

---

## 13. 名詞小抄

| 名詞 | 白話說明 |
|---|---|
| API | 讓兩個程式依約定互相呼叫的介面 |
| HTTP route | 一個 API 網址與方法，例如 `POST /api/jobs` |
| Schema | 資料格式規格，例如哪些欄位必填、型別是什麼 |
| ORM | 用 Python 類別操作關聯式資料庫的工具 |
| Migration | 可追蹤、可重播的資料庫結構變更 |
| Transaction | 一組操作全部成功才提交，失敗則全部取消 |
| Row lock | 更新時暫時鎖住某一列，避免同時修改互相覆蓋 |
| LLM | 能理解與產生文字的大型語言模型 |
| Token | 模型處理文字時使用的片段單位，不完全等於字數 |
| Grounding | 要求模型產出能在來源資料中找到證據 |
| Fallback | 主要方法失敗時採用的備援方法 |
| Prompt | 傳給模型的指令與資料 |
| MCP | 讓 AI Agent 發現並呼叫工具的協定 |
| CI | 每次提交自動執行檢查與測試 |
| CD | 自動產出或部署已通過檢查的版本 |
| Container | 包含程式和執行環境的隔離單位 |
| Webhook | 事件發生時主動呼叫另一個服務的 URL |

讀完後最好的下一步，是依照第 6 節跑起服務，再沿著第 3 節的請求流程逐個下 breakpoint 或加入暫時 log。當你能親口解釋一筆資料怎麼從表單走到資料庫與通知，這個專案才真正成為你的作品。
