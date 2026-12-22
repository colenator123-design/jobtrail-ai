# 截圖索引

全部來自本機實際執行（2026-12-22）：Docker Compose、n8n 3.7.4、PostgreSQL 17、Ollama `qwen3:1.7b`。職缺使用虛構公司；Discord Webhook 在截圖時以本機 HTTP 接收端代替。

| 檔案 | 內容 | 建議放在投影片的位置 |
|---|---|---|
| 01_n8n_form_mobile.png | 手機版 n8n 表單 | 流程起點：使用者怎麼輸入 |
| 02_n8n_form_submitted.png | 送出後的確認頁 | 同上 |
| 03_n8n_intake_workflow.png | 收件工作流畫布 | n8n 工作流設計 |
| 04_n8n_daily_workflow.png | 每日提醒工作流（含判斷與手動執行節點） | n8n 工作流設計 |
| 05_n8n_weekly_workflow.png | 每週週報工作流 | n8n 工作流設計 |
| 06_n8n_intake_execution.png | 收件流程實際執行成功（11.7 秒） | Demo／成果 |
| 07_n8n_daily_execution.png | 每日提醒執行成功，走 true 分支 | Demo／成果 |
| 08_api_swagger.png | FastAPI 自動產生的 API 文件 | 後端架構 |
| 09_api_stats.png | `/api/stats` 流程成效指標 | 流程再造：怎麼量測 |
| 10_api_daily_digest.png | `/api/digest/daily` 回傳內容（只列原因，不附建議文字） | n8n 與 API 的分工 |
| 11_eval_results.png | Prompt 評估：混合抽取對照只用規則 | 提示詞工程 |
| 12_pytest_coverage.png | 89 個測試、覆蓋率 95%（截圖時的數量） | 品質與 CI |
| 13_github_actions.png | GitHub Actions 三個 job 全部通過 | CI/CD |
| 14_mcp_session.png | MCP 工具清單、呼叫結果、違規被拒 | FastMCP |
| 15_notification_card.png | 通知卡片文字 | Demo／成果 |
| 16_n8n_gmail_workflow.png | Gmail 回信偵測工作流與隱私設計註記 | 隱私設計／流程自動化 |
| 17_n8n_skills_form.png | 更新技能表單：勾選刪除、輸入新增 | 介面／流程自動化 |
| 18_n8n_status_form.png | 更新投遞狀態表單：選職缺與新狀態 | 介面／流程自動化 |
| 19_n8n_status_rejected.png | 不合法的狀態變更被擋下，顯示中文原因 | 業務規則／狀態機 |
| 20_argocd_app_tree.png | Argo CD：已同步到 CI 提交的部署 commit，資源全部健康 | GitOps／CD |
