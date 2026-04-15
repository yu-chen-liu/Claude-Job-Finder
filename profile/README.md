# Profile 設定說明

本目錄存放所有候選人的履歷與求職條件。每位候選人各自擁有一個子資料夾。

---

## 目錄結構

```
profile/
├── README.md                    ← 本說明文件
├── default_candidate.txt        ← 預設候選人（執行時若不指定 --candidate 則讀此檔）
├── schedule.yaml                ← 每日排程設定
├── schedule.example.yaml        ← 排程設定範例
├── resume.example.md            ← 履歷範本
├── criteria.example.yaml        ← 求職條件範本
│
├── alice/                       ← 候選人資料夾（以名字或代號命名）
│   ├── resume.md                ← 履歷
│   └── criteria.yaml            ← 求職條件
│
└── bob/
    ├── resume.md
    └── criteria.yaml
```

> **隱私注意**：`resume.md`、`criteria.yaml`、`default_candidate.txt` 已加入 `.gitignore`，不會進入版本控制。`schedule.yaml` 不含個人資料，可視情況入 git。

---

## 新增候選人

### 步驟 1：建立候選人資料夾

資料夾名稱即為後續 `--candidate` 的引數，建議使用英文小寫或底線。

```bash
mkdir profile/alice
```

### 步驟 2：填寫履歷

複製範本並編輯：

```bash
cp profile/resume.example.md profile/alice/resume.md
```

開啟 `profile/alice/resume.md`，依照格式填入：

| 區塊 | 說明 |
|------|------|
| 基本資訊 | 姓名、目標職位、年資、所在地、工作型態偏好 |
| 工作經歷 | 公司、職稱、日期、成就描述、使用技術 |
| 技能 | 程式語言、工具、雲端平台、資料庫、軟實力 |
| 學歷 | 學校、學位、畢業年份 |
| 語言能力 | 各語言的熟練程度 |

> 履歷內容愈詳細，Claude 的媒合分析愈準確。

### 步驟 3：填寫求職條件

複製範本並編輯：

```bash
cp profile/criteria.example.yaml profile/alice/criteria.yaml
```

開啟 `profile/alice/criteria.yaml`，重要欄位說明：

```yaml
keywords:              # 搜尋關鍵字（OR 邏輯，至少填一個）
  - 數據工程師
  - Data Engineer

salary:
  min: 60000           # 最低可接受月薪（台幣）
  preferred: 80000     # 理想月薪

locations:             # 可接受的工作地點
  - 台北市
  - 新北市

remote_ok: true        # 是否接受遠端工作

experience_years: [2, 8]  # 可接受的要求年資範圍 [最少, 最多]

platforms:             # 要搜尋的平台
  - 104
  - cake
  - 1111
  - ejob
```

### 步驟 4：測試執行

```bash
python run.py --candidate alice
```

結果會存到 `.tmp/runs/alice/` 下。

---

## 設定預設候選人

若只有一位常用候選人，或想省略每次輸入 `--candidate`：

```bash
echo alice > profile/default_candidate.txt
```

之後直接執行即可：

```bash
python run.py
```

若要切換預設：

```bash
echo bob > profile/default_candidate.txt
```

---

## 設定每日排程

### 步驟 1：建立排程設定檔

```bash
cp profile/schedule.example.yaml profile/schedule.yaml
```

### 步驟 2：編輯 schedule.yaml

```yaml
runs:
  - candidate: alice
    schedule: "0 8 * * *"      # 每天 08:00

  - candidate: bob
    pages: 2                   # 只爬 2 頁
    platforms: [104, cake]     # 只搜尋這兩個平台
    schedule: "0 9 * * 1-5"   # 週一至週五 09:00
```

cron 欄位格式為標準 5 欄：`分 時 日 月 週`

| 範例 | 說明 |
|------|------|
| `0 8 * * *` | 每天 08:00 |
| `0 9 * * 1-5` | 週一至週五 09:00 |
| `30 7 * * 1` | 每週一 07:30 |
| `0 8 1 * *` | 每月 1 日 08:00 |

### 步驟 3：啟動排程器

```bash
python tools/scheduler.py
```

排程器會持續在背景等待並在指定時間自動執行，按 `Ctrl+C` 停止。

若想讓排程器在電腦重開後自動啟動，可使用 Windows 工作排程器或 `pm2` 等工具管理此程序。

---

## 常見問題

**Q：執行時出現「找不到候選人資料夾」**

確認資料夾名稱與 `--candidate` 引數完全一致（區分大小寫）：

```
profile/alice/    →  python run.py --candidate alice   ✅
profile/Alice/    →  python run.py --candidate alice   ❌
```

**Q：想讓不同候選人使用不同關鍵字**

在各自的 `criteria.yaml` 設定不同的 `keywords`，或在排程設定裡加上 `keyword: 指定關鍵字` 覆蓋。

**Q：舊版的 profile/resume.md 還能用嗎？**

可以。未建立 `default_candidate.txt` 且 `profile/resume.md` 存在時，系統會自動沿用舊版設定，不需搬移。

若要遷移到新格式：

```bash
mkdir profile/我的名字
mv profile/resume.md profile/我的名字/resume.md
mv profile/criteria.yaml profile/我的名字/criteria.yaml
echo 我的名字 > profile/default_candidate.txt
```
