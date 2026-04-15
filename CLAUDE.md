# Job-Finder

本地求職自動化助手。自動爬取多個求職平台、用 Claude API 與使用者履歷做深度媒合、產生結構化報告。支援每日自動排程 + Email 通知。

## Agent Instruction
- 你協助建置與維護一個本地求職助手工具
- 主要使用者為台灣求職者,以繁體中文為主
- 所有程式與文件都放在 WAT 架構下

## WAT 架構

**Workflows**(`/workflows`)
- 流程說明文件(Markdown),描述各模組如何組合運作

**Agents**(`/agents`)
- Claude 角色定義與輸出 JSON schema 規範

**Tools**(`/tools`)
- 實際執行的 Python 模組:爬蟲、Claude 呼叫、儲存、通知、排程

## 資料夾架構
```
/Job-finder
├── /workflows     流程文件
├── /agents        Claude 角色 + schema
├── /tools         Python 模組
├── /profile       使用者履歷與偏好(不入 git)
├── /.tmp          快取與執行紀錄(不入 git)
└── /.env          API keys(不入 git)
```

## 開發階段(MVP 分階段)
- **v0.1**:單一平台(104) + 單階段 Sonnet 媒合 + console 輸出
- **v0.2**:4 平台並行 + 兩階段(Haiku 篩選 + Sonnet 深度)+ 快取
- **v0.3**:每日自動排程 + Email 通知 + Health check
- **v0.4**:Web UI + 匯出 + 測試

## 使用責任與 ToS

本工具為個人自動化助手,協助使用者管理求職流程。
- 使用者需自行評估各求職平台的 Terms of Service 風險
- 預設爬蟲低速率(每請求間隔 ≥3 秒),模擬人類瀏覽頻率
- 禁止用途:商業用途、資料轉售、大量分發、繞過驗證碼、登入私人區域
- 若平台寄出停用通知,應立即停止該平台爬取

## 隱私聲明

- 本工具僅將資料送至 Anthropic API,無其他外送
- Anthropic 預設不使用 API 資料進行模型訓練(見 Anthropic 資料使用政策)
- 履歷、搜尋條件、職缺快取僅存於本機 `.tmp/` 與 `profile/`
- `.env` 與 `profile/resume.md` 等個人檔案皆在 `.gitignore`,不會進入版本控制
