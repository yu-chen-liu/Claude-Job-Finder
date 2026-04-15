# scratch/

開發用的測試工具與實驗腳本。**不是生產程式碼**,可以隨時修改或整個刪掉。

## test_crawler.py — 多平台流程測試(唯一)

快速驗證任一個或所有平台的 pipeline(爬蟲 → Claude 媒合 → 輸出)。任何時候想確認「某平台還能跑嗎」、「改了程式有沒有壞掉」、「快取還有沒有命中」都用這支。

### 目前支援的平台
- `104` — 104 人力銀行(requests + JSON API)
- `cake` — Cake / cake.me(requests + BeautifulSoup)
- `1111` — 1111 人力銀行(Playwright,需 chromium)
- `ejob` — 台灣就業通(Playwright + ASP.NET 表單填寫)

新平台加到 `tools/crawlers/` 後,在 `test_crawler.py` 的 `PLATFORMS` registry 註冊即可。

### 常用指令

```bash
# 預設:criteria.yaml 裡所有已啟用的平台,關鍵字用第一個,每平台爬 1 頁,總共 Claude 媒合前 3 筆
python scratch/test_crawler.py

# 只測單一平台
python scratch/test_crawler.py --platform 104
python scratch/test_crawler.py --platform cake

# 只爬蟲不花錢(確認 API 還活著)
python scratch/test_crawler.py --no-match

# 平台改版時的第一步:看原始結構(每個平台的 inspect 輸出不同)
python scratch/test_crawler.py --platform 104 --inspect   # dump JSON
python scratch/test_crawler.py --platform cake --inspect  # dump HTML card

# 存原始資料當 fixture 或證據
python scratch/test_crawler.py --platform 104 --inspect --save-raw scratch/104_sample.json
python scratch/test_crawler.py --platform cake --inspect --save-raw scratch/cake_sample.html

# 自訂關鍵字
python scratch/test_crawler.py --keyword "python"

# 更大規模測試
python scratch/test_crawler.py --pages 3 --top 10
```

### 預期輸出

**正常情況下**:
- 爬蟲回傳 ~30 筆/頁
- 每筆 Claude 媒合回傳合法 JSON
- 第 2 筆開始應該看到 `cache_r > 0`(快取命中)
- 總成本 ~$0.013/筆(cached)
- 第一次跑後 5 分鐘內重跑,cache_r 會更高

**壞掉時的訊號**:
- `fetched 0 jobs` → 104 API 改版或被封鎖,用 `--inspect` debug
- `cache hit rate < 50%` → system prompt 可能低於門檻(2048 tokens for Sonnet)
- `ValidationError` → Claude 輸出 JSON 不符 schema,檢查 `agents/matcher_agent.md`
- `AuthenticationError` → `.env` 裡的 `ANTHROPIC_API_KEY` 失效

### 成本參考(Sonnet 4.6)

| 情境 | 成本/筆 | 備註 |
|---|---|---|
| 冷快取(第 1 筆) | ~$0.030 | 需要寫入 cache_write |
| 熱快取(第 2 筆起) | ~$0.013 | cache_read 只要 10% 費用 |
| 每 100 筆 | ~$0.30–0.50 | 視 JD 長度 |

### 未來會補的平台

`test_cake.py`、`test_1111.py`、`test_ejob.py` 等待 v0.2 實作對應爬蟲後加入。
