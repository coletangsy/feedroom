# Feedroom

Feedroom 在本機 Mac 排程整理 AI 與資料科學消息，並以香港粵語發佈到 Threads。三種帖文共用 `AI Threads` 主題標籤。 [AI Threads 主題](https://www.threads.com/search/?q=aithreads&serp_type=tags&hl=zh-hk) · [Threads 主題標籤](https://developers.facebook.com/documentation/threads/posts#topic-tags)

## Threads 帖文與範例

| 帖文 | 香港時間 | 讀者會看到甚麼 |
| --- | --- | --- |
| [每日 AI 摘要](#每日-ai-摘要) | 每日 09:30 | 當日新聞、研究同工具更新，通常五至六則，每則一張圖卡 |
| [今日讀一篇](#今日讀一篇) | 星期一至六 15:00 | 一篇 arXiv 論文、一至兩句粵語摘要同原文連結 |
| [每週 AI 摘要](#每週-ai-摘要) | 週日 18:00（待啟用） | 最多三則本週重點，每則一至兩張圖卡，附原文連結 |

### 每日 AI 摘要

首行是香港日期，接着逐行列出短標題。每篇最多六則。證據不足或受 500 字元上限所限時，篇幅可以短於五則。圖卡依標題順序排列，附來源，並在有足夠原文資料時補上摘要。以下是 2026 年 11 月 29 日已發佈的帖文，附六張圖卡。

```text
2026-11-29
• LM Warden 團隊審計32個開源應用 26個浪費LLM token
• 美團等提出 AutoRL 多代理系統自動監督強化學習
• 論文倡議代理式機械人並提出評估框架
• 新報告為代理式電腦圖形學提出統一分類法
• WorldCrafter 用隱式3D記憶生成一致影片世界模型
• Dream-RSI 用歷史探索樹重播改進探索策略
```

[LM Warden 審計](https://lmwarden.com/leanprompt/audits/) · [AutoRL](https://arxiv.org/abs/2611.17790) · [Agentic Robotics](https://arxiv.org/abs/2611.18359) · [Agentic Computer Graphics](https://arxiv.org/abs/2611.01860) · [WorldCrafter](https://arxiv.org/abs/2609.24984) · [Dream-RSI](https://arxiv.org/abs/2609.14858)

同一篇日更的 WorldCrafter 圖卡摘要。

> WorldCrafter 學習可相機查詢嘅隱式 3D 記憶，將歷史觀察壓縮成目標視角 token，再配合近期時序上下文同少步蒸餾，支援由單張圖或文字提示串流探索場景。

### 今日讀一篇

純文字帖文依次顯示香港日期、欄目名、論文標題、粵語摘要及 arXiv 連結。摘要從原文交代研究問題、方法或發現。以下為 2026 年 11 月 29 日生成的預覽。

```text
2026-11-29
今日讀一篇
Benchmark Radar: A Living Database and Search Engine for AI Benchmarks and Evaluation
針對研究者同開發者難以尋找相關評估、定位benchmark數據集同代碼，以及理解分數背後設定嘅問題，作者提出Benchmark Radar呢個持續更新嘅資料庫同搜尋引擎，結合每日發現同可搜尋目錄，並保留來源引用，方便查閱候選benchmark同評估證據。
https://arxiv.org/abs/2609.11115
```

[Benchmark Radar 原文](https://arxiv.org/abs/2609.11115)

### 每週 AI 摘要

週報取代 Sunday Notes，主要選取香港時間週一至週日截稿前已發佈的日更故事，最多可補選一則本週發佈的原文。帖文附涵蓋日期及各則原文連結。第一張卡交代消息，有足夠原文資料時，第二張補充運作方式、評測條件或限制。以下為 2026 年 11 月 16–22 日的預覽，包含三則消息、六張圖卡。

```text
2026-11-22
每週 AI 摘要｜11/16–11/22（香港時間）
• AWS 推出分散式 KV 快取代理技能助減成本
https://aws.amazon.com/blogs/machine-learning/cut-self-hosted-llm-cost-and-latency-with-the-distributed-kv-caching-agent-skill
• AWS 正式推出 Amazon Textract Insights
https://aws.amazon.com/blogs/machine-learning/announcing-amazon-textract-insights-verifiable-generative-ai-for-documents
• Google 在 Gemini API 預覽推出 Tool Retrieval
https://blog.google/innovation-and-ai/technology/developers-tools/gemini-api-tool-retrieval
```

[分散式 KV 快取原文](https://aws.amazon.com/blogs/machine-learning/cut-self-hosted-llm-cost-and-latency-with-the-distributed-kv-caching-agent-skill/) · [Textract Insights 原文](https://aws.amazon.com/blogs/machine-learning/announcing-amazon-textract-insights-verifiable-generative-ai-for-documents/) · [Tool Retrieval 原文](https://blog.google/innovation-and-ai/technology/developers-tools/gemini-api-tool-retrieval/)

兩張 Textract Insights 圖卡共用標題，摘要各自聚焦於推出內容及使用方法。

1. AWS 宣布 Amazon Textract Insights 正式可用，用戶可用自然語言描述所需欄位，提交文件或混合文件包。系統會回傳附信心分數及頁面級根據的結構化結果，毋須訓練模型。
2. 每份藍圖以 JSON Schema 定義欄位，可選公共藍圖或自訂；提交 S3 內最多 3,000 頁單一檔案並開啟拆分。系統會把混合文件包拆成子文件、配對藍圖並以 StartDocumentInsights 非同步擷取，每個值傳回頁面及座標根據。

## 架構

![Feedroom 架構圖，顯示本機排程、每日摘要、下午論文、週報、發佈紀錄和 Threads 圖卡流程](docs/diagrams/feedroom-architecture.png)

本機 Mac 透過 Docker Compose 執行 Feedroom，SQLite 保存發佈紀錄，私人 Cloudflare R2 bucket 儲存 Threads 圖卡。 [可捲動架構圖](docs/diagrams/feedroom-architecture.html) · [架構與發佈流程](ARCHITECTURE.md)

## 本機 Docker

在運行每日摘要的電腦安裝 Docker 和 Compose v2。在 repo 根目錄建立本機 `.env`、建置映像，並先看一次來源預覽。Git 會忽略 `.env`。 [.env.example](.env.example)

```sh
cp -n .env.example .env
docker compose build feedroom
docker compose run --rm feedroom preview
```

`preview` 預設直接採用來源標題，可在未設定憑證時執行。要預覽正式的粵語摘要，在 `.env` 填入 `OPENROUTER_API_KEY` 和支援結構化輸出的 `OPENROUTER_MODEL`，再執行編輯預覽。兩種預覽都以收集日期作為香港日期，並將可用草稿輸出為 JSON。 [OpenRouter 結構化輸出](https://openrouter.ai/docs/guides/features/structured-outputs)

```sh
docker compose run --rm feedroom preview --editorial
```

### 圖卡預覽

`preview --cards-dir` 依帖文清單的順序為每則消息輸出一張 1080 × 1350 px PNG。每張卡頂部標示「每日 AI 摘要」。JSON 的 `draft.text` 是香港日期及標題清單，`draft.cards` 包含相同標題、摘要、來源與原文網址，`card_images` 對應由 `01.png` 開始的圖檔。預覽 JSON 的 `draft.source_urls` 和發佈紀錄會按標題順序保存原文連結。輸出目錄須是新目錄，重跑可另選目錄。

在 Python 環境安裝 `.[cards]` 及 Chromium 後，可用測試資料重播。範例 JSON 收錄五則虛構消息，預覽毋須憑證。

```sh
python -m pip install '.[cards]'
python -m playwright install --only-shell chromium
feedroom preview --candidates tests/fixtures/card_candidates.json --cards-dir build/cards-fixture
```

來源模式摘錄來源摘要的首一至兩句完整句子。加上 `--editorial` 可用 OpenRouter 撰寫有來源支持的粵語標題及一至兩句圖卡摘要。每則編輯標題保留開頭的主要消息，最多 40 字元，補充細節放在圖卡摘要。可用細節不足時會省略摘要，並為已選的標題保留一張卡。

Docker 的 `cards` target 隨附 Chromium 和 Noto CJK 字型。以下使用同一份五則消息的 fixture，並將圖檔寫入本機 `build/`。 [Playwright Docker 文件](https://playwright.dev/python/docs/docker)

```sh
mkdir -p build
docker build --target cards -t feedroom-cards:preview .
docker run --rm --init --ipc=host --network none \
  --mount "type=bind,source=$PWD/tests/fixtures/card_candidates.json,target=/fixtures/cards.json,readonly" \
  --mount "type=bind,source=$PWD/build,target=/output" \
  feedroom-cards:preview preview --candidates /fixtures/cards.json --cards-dir /output/cards-docker
```

### 每週 AI 摘要的預覽及發佈

`weekly-preview` 以香港時間週一 00:00 至指定截稿時間試排選題。SQLite 紀錄中，實際在期內發佈的日更可以納入，原文早於本週亦可。週報最多三則，其中最多一則可從本週發佈的原文補選。只有日期的來源按香港日曆日比較。缺少 Threads 發佈時間的舊紀錄視為時間未確認。Hacker News 提交時間及 TLDR、DAIR.AI 的週刊日期均無法確認原文日期。

每則故事用一至兩張淡灰綠圖卡。同一故事的圖卡共用主標題和字級，第二張直接補上機制、評測條件或限制。標題和圖卡內容以每則所連結的原文為依據。帖文包含涵蓋日期與原文網址，並在 500 字元內按重要性保留可容納的故事。

設定 `OPENROUTER_API_KEY`、`OPENROUTER_MODEL` 及 `THREADS_ACCOUNT_ID` 後，可用下列指令生成草稿。`--daily-journal` 可指定現有 SQLite 紀錄，CLI 以唯讀模式開啟。加上 `--candidates` 可重播既有的 `feedroom collect` JSON，並補讀清單缺少的已發佈日更原文。需要圖卡時提供新的 `--cards-dir`。

```sh
feedroom weekly-preview --as-of 2026-11-22T18:00:00+08:00 \
  --daily-journal state/threads.sqlite3 --cards-dir build/weekly-2026-11-22
```

週報使用現有的 Threads 和 R2 媒體設定執行 `feedroom-cards weekly-publish`。預定時段及預設截稿均為週日 18:00 HKT。現行 Mac 排程已備妥週報設定，待下午論文摘要驗收後啟用。若跨午夜重跑，為指令加上 `--as-of YYYY-MM-DDT18:00:00+08:00`，填原定的週日日期與截稿時間。指令沿用該週日的 `:weekly` 紀錄，會查證尚未確認的發佈和接續尚未完成的圖卡。空週會跳過。

### 用 R2 發佈圖卡

本機可以用 `publish --with-cards` 發佈當日摘要。Feedroom 會按香港日期把 PNG 放到專用的私人 R2 bucket，路徑為 `threads/YYYY-MM-DD/`。一張圖卡會發成單圖，多張會按摘要順序發成輪播。Meta 透過有效一小時的簽名網址讀取圖卡。 [Threads 輪播文件](https://developers.facebook.com/documentation/threads/posts#carousel-posts) · [R2 簽名網址](https://developers.cloudflare.com/r2/api/s3/presigned-urls/)

建立私人 bucket `feedroom-media` 和一組只限該 bucket 的 **Object Read & Write** S3 憑證。將以下變數填入本機 `.env`。請保留 bucket 的私人設定。 [R2 憑證設定](https://developers.cloudflare.com/r2/api/tokens/)

```dotenv
FEEDROOM_MEDIA_R2_ACCOUNT_ID=
FEEDROOM_MEDIA_R2_BUCKET=feedroom-media
FEEDROOM_MEDIA_R2_ACCESS_KEY_ID=
FEEDROOM_MEDIA_R2_SECRET_ACCESS_KEY=
```

```sh
docker compose --profile cards build feedroom-cards
docker compose --profile cards run --rm feedroom-cards publish --with-cards
```

兩種日更發佈方式共用同一時段的紀錄。同一香港日期已發佈日更時，指令回傳 `already_published`。Mac 的日更排程使用 `feedroom-cards publish --with-cards`，純文字發佈則用 `feedroom publish`。圖卡指令可以重用已確認的圖片容器，繼續未完成的輪播。若 Threads 將已保存的貼文容器標為 `ERROR` 或 `EXPIRED`，須先核對當日發佈紀錄。

### Threads 帳戶與試帖

在 Meta 建立 Threads App，用已加入的 tester 帳戶作首次驗證。將該帳戶的數字使用者 ID 填入 `THREADS_ACCOUNT_ID`，並將同一帳戶的長效 Threads User Access Token 填入 `THREADS_ACCESS_TOKEN`。Token 需具備 `threads_basic` 和 `threads_content_publish`。由操作者在到期前用 Meta 的 `refresh_access_token` 更新憑證。 [Meta 開始使用](https://developers.facebook.com/documentation/threads/get-started) · [發佈權限](https://developers.facebook.com/documentation/threads/posts#permissions)

確認編輯預覽和目標帳戶後，執行以下指令發佈試帖。成功時 CLI 會回傳 `published` 和 `post_id`。

```sh
docker compose run --rm feedroom publish
```

上述純文字發佈會先核對 token 帳戶，並以執行當日的香港日期撰稿。草稿通過驗證後，程式建立附有主題標籤的純文字 Threads container，省略連結附件與 AI 自我揭露欄位，待它就緒才發佈。Meta 仍可自行加上 AI 標籤。同一時段已有帖文會回傳 `already_published`，無合適消息則跳過。若發佈回應中斷，重跑會先查原 container 和帳戶帖文。狀態仍不明時會暫停新發佈。 [Meta 發佈流程](https://developers.facebook.com/documentation/threads/posts) · [Meta 發佈狀態](https://developers.facebook.com/documentation/threads/troubleshooting)

### 下午「今日讀一篇」

日更收集後會把 `reading` 清單保存在 Compose 的 `threads-state` volume。下午優先用同一帳戶、同一香港日期的清單，按原有排序找一篇能讀到 arXiv 原文摘要的論文。若草稿驗證後仍無法放入合格摘要，便試下一篇。清單缺失、過期或沒有合適論文時，會重新收集 Hugging Face Daily Papers 和 DAIR.AI，並可再試一次快照中未讀到的摘要。可從任一來源選題，但原文連結必須指向 arXiv 論文頁。發佈時按帳戶歷史排除已刊出的論文，沒有合資格論文便跳過。

先用 Docker 預覽並核對選題、粵語摘要、原文連結和字數。預覽需要 OpenRouter 設定。若已配置 `THREADS_ACCOUNT_ID`，預覽會嘗試讀取該帳戶的候選快照，並唯讀核對已配置的 SQLite 或 R2 發佈紀錄。輸出的 `candidate_source` 會標示用快照 `cached` 或重新收集 `fresh`。

```sh
docker compose --env-file .env build feedroom
docker compose --env-file .env run --rm feedroom paper-preview
```

Mac 星期一至六 15:00 HKT 透過 Compose 執行 `feedroom-cards paper-publish`，與每日摘要共用 Docker context、Compose project、`.env`、快照及發佈紀錄。

### 主機排程與發佈紀錄

現行 Mac 以香港時間運行 LaunchAgent。主機須保持開機，Docker Desktop 須已啟動。各任務在 `desktop-linux` context 使用同一個 `feedroom` Compose project、`cards` profile 和 `.env`。輸出及錯誤紀錄在 `~/Library/Logs/Feedroom/`。

| 香港時間 | Compose 服務及指令 | 截至 v00003 的 Mac 排程 |
| --- | --- | --- |
| 每日 09:30 | `feedroom-cards publish --with-cards` | `local.feedroom.publish` 已載入 |
| 星期一至六 15:00 | `feedroom-cards paper-publish` | `local.feedroom.paper` 已載入 |
| 週日 18:00 | `feedroom-cards weekly-publish` | 設定已備妥，待 [#24](https://github.com/coletangsy/feedroom/issues/24) 驗收後載入 |

論文排程的 `StartCalendarInterval` 用 `Weekday` 1–6。LaunchAgent 執行前亦會核對香港日期，避免 Mac 在星期日喚醒時補跑錯過的論文摘要。

在其他主機使用 cron 時，把以下 UTC 範例的路徑換成實際 checkout 和 Docker 路徑。啟用週報時，如仍有 Sunday Notes 觸發器，先停用該觸發器。

```cron
30 1 * * * cd "/absolute/path/to/feedroom" && "/absolute/path/to/docker" compose -p feedroom --env-file .env --profile cards run --rm --no-deps --pull never -T --interactive=false feedroom-cards publish --with-cards
0 7 * * 1-6 cd "/absolute/path/to/feedroom" && "/absolute/path/to/docker" compose -p feedroom --env-file .env --profile cards run --rm --no-deps --pull never -T --interactive=false feedroom-cards paper-publish
# 啟用週報後加入以下排程。
# 0 10 * * 0 cd "/absolute/path/to/feedroom" && "/absolute/path/to/docker" compose -p feedroom --env-file .env --profile cards run --rm --no-deps --pull never -T --interactive=false feedroom-cards weekly-publish
```

Compose 用 `threads-state` volume 保存 `/data/threads.sqlite3` 及每個帳戶的 `/data/reading-<帳戶 ID>.json`。每個帳戶在同一香港日期及時段最多發佈一次。搬遷主機前先備份 volume，切換排程前先處理未確認的發佈，並確認新環境讀到同一份歷史。每個帳戶的每個時段只啟用一個觸發器。

### 發版

1. 版本由 `v00001` 起順序遞增。每版從最新 `main` 建立短期的 `release/vXXXXX` 分支，例如 `release/v00001`。本版功能和修正的 PR 以該分支為 base，改動記在 [CHANGELOG.md](CHANGELOG.md) 的 `Unreleased`。
2. 整批驗收後，把本版的條目移到 `## [v00001] - YYYY-MM-DD` 這類同版本區段，填上實際發版日期。從 release 分支開定版 PR 至 `main`，通過 PR 檢查後合併。
3. 到 GitHub 核對同名 release PR 的合併 SHA，並確認 [Feedroom checks](.github/workflows/feedroom-checks.yml) 在 `main` 上對該 SHA 的 push 執行成功。把同版本的 Git tag 指向該 SHA，並使用該版 changelog 發佈同名 GitHub Release。重試前核對既有 tag 的 SHA 及 Release 的版本和內容。
4. 發佈後，按下方流程用該 Git tag 建置及驗證同版本的 Docker 映像。

### 本機 Docker 映像政策

更新前用 `launchctl print "gui/$(id -u)/local.feedroom.publish"` 和 `launchctl print "gui/$(id -u)/local.feedroom.paper"` 核對 Mac 已載入的每日及論文任務。如果已啟用週報，一併核對其 LaunchAgent。待工作結束後再切換映像。若另有時段排程使用 `feedroom` 服務，按實際 Compose 設定更新它的 `runtime` target，並用 `--help` 驗證該服務。

排程主機在 `.env` 使用明確的版本，例如 `FEEDROOM_CARDS_IMAGE=feedroom-cards:v00001`。未設定這項變數時，Compose 會繼續使用以 project 命名的映像。從舊版遷移時，可沿用現有映像，待正式版本通過驗證再設定 `.env`。

1. 從同步到 `origin/main` 的乾淨排程 checkout 操作。用 `df -h /System/Volumes/Data` 和 `docker --context desktop-linux system df` 檢查 Mac 可用空間、映像及建置快取。有足夠主機空間才建置。若排程日誌顯示 Docker 無法啟動，先檢查 Docker Desktop 的主機日誌和磁碟，再查 Threads。
2. 選定已發佈的 GitHub Release，並核對 Git tag 指向定版 PR 的合併 SHA。用獨立 worktree 從該 tag 建置，例如 `feedroom-cards:v00001`。OCI labels 記錄版本及完整 Git SHA。相同版本的映像可在兩項 label 都相符時重用。記下目前的 `.env` 映像設定、Compose 選用的標籤，以及現有映像的 ID。沿用原有標籤，保留映像至切換驗證完成。

   ```sh
   version=v00001
   git fetch origin tag "$version"
   revision=$(git rev-parse "refs/tags/$version^{commit}")
   release_checkout=$(mktemp -d "${TMPDIR:-/tmp}/feedroom-release.XXXXXX")
   git worktree add --detach "$release_checkout" "$revision"
   repository=feedroom-cards
   active=$(docker --context desktop-linux compose -p feedroom --env-file .env --profile cards config --images feedroom-cards)
   if previous_id=$(docker --context desktop-linux image inspect --format '{{.Id}}' "$active" 2>/dev/null); then
     printf '%s %s\n' "$active" "$previous_id"
   fi
   candidate="${repository}:$version"
   if ! docker --context desktop-linux image inspect "$candidate" >/dev/null 2>&1; then
     docker --context desktop-linux build --target cards \
       --label "org.opencontainers.image.version=$version" \
       --label "org.opencontainers.image.revision=$revision" --tag "$candidate" "$release_checkout"
   fi
   docker --context desktop-linux image inspect \
     --format '{{.Id}} {{index .Config.Labels "org.opencontainers.image.version"}} {{index .Config.Labels "org.opencontainers.image.revision"}}' "$candidate"
   test "$(docker --context desktop-linux image inspect \
     --format '{{index .Config.Labels "org.opencontainers.image.version"}} {{index .Config.Labels "org.opencontainers.image.revision"}}' "$candidate")" \
     = "$version $revision"
   ```

3. OCI labels 核對通過後，用發佈版本的 fixture 渲染並核對 `card_images` 有五張圖卡。標籤或渲染核對失敗時，保留現有設定並檢查候選映像。

   ```sh
   docker --context desktop-linux run --rm --pull never --network none \
     --mount "type=bind,src=$release_checkout/tests/fixtures/card_candidates.json,dst=/tmp/card-candidates.json,readonly" \
     "$candidate" preview --candidates /tmp/card-candidates.json --cards-dir /tmp/card-check
   ```

   驗證通過後，在排程 checkout 的 `.env` 將 `FEEDROOM_CARDS_IMAGE` 設為 `$candidate` 的值，再核對 Compose 選用該版本、沿用 `feedroom_threads-state` 掛載至 `/data`，並確認排程服務可正常啟動。

   ```sh
   test "$(docker --context desktop-linux compose -p feedroom --env-file .env --profile cards config --images feedroom-cards)" = "$candidate" &&
   docker --context desktop-linux compose -p feedroom --env-file .env --profile cards \
     run --rm --no-deps --pull never -T --interactive=false feedroom-cards --help
   ```

   若切換後的檢查失敗，還原 `.env` 原有的映像設定，再核對 Compose 設定及執行 `--help`。完成或停止驗證後，用 `git worktree remove "$release_checkout"` 移除暫存 checkout。

4. 切換驗證通過後，核對所有已載入的排程及現有容器使用的映像。確認舊映像已無依賴，再用 `docker --context desktop-linux image rm --no-prune` 移除被取代的 Feedroom 排程映像標籤，包括同一映像的舊回退標籤。保留 volumes。把版本、Git SHA、前後 image ID、已移除的標籤和驗證結果記錄在 Git 忽略的 `build/docker-images/`。日後如需回退，從上一個已驗證的 release tag 重建映像，再走同一套驗證及切換流程。

## 來源與選題

`feedroom collect` 收集、正規化、評分和去重，並輸出 JSON。`latest` 收錄最近 36 小時的新聞、文章和 releases。`reading` 預設回看 90 日，收錄 Hugging Face Daily Papers 上至少有 100 個 upvote 的論文，並檢查 DAIR.AI 最近一期涵蓋期已完結的週刊。兩個來源的論文以 arXiv 連結去重，最多共八篇候選。清單會為合資格的 DAIR.AI 論文預留一個位置。 [Hugging Face Daily Papers API](https://huggingface.co/docs/huggingface_hub/main/en/package_reference/hf_api#huggingface_hub.HfApi.list_daily_papers) · [DAIR.AI Papers](https://academy.dair.ai/papers)

撰稿前會合併同一事件的報道，並嘗試補讀已配置來源的文章正文。補讀遵守 `robots.txt`，遇到封鎖或正文太短時沿用來源摘要。OpenRouter 根據每組事件的證據撰寫短標題，程式核對事件 ID、數字、格式和字數。收集失敗的來源會記錄在 `collection_errors`，其餘來源繼續收集。

### 主要研究與工程來源

- OpenAI 官方綜合 feed 提供 Research 和 Signals 文章。 [OpenAI RSS](https://openai.com/news/rss.xml)
- Anthropic 文章從官方頁面讀取摘要和日期。 [Anthropic News](https://www.anthropic.com/news) · [Anthropic Research](https://www.anthropic.com/research)
- Google 和 Google DeepMind 的官方 blog 提供模型、研究、科學和應用文章。 [DeepMind Blog](https://deepmind.google/blog/rss.xml) · [Google Research](https://research.google/blog/rss/) · [Google Innovation & AI](https://blog.google/innovation-and-ai/rss/)
- Apple、Meta 和 Microsoft 補充機器學習研究與工程實務。 [Apple Machine Learning Research](https://machinelearning.apple.com/) · [Meta Engineering AI Research](https://engineering.fb.com/category/ai-research/feed/) · [Microsoft Research](https://www.microsoft.com/en-us/research/feed/)
- Netflix、Spotify 和 Uber 補充推薦系統、資料平台和 AI 工程。Uber 讀取官方工程頁當頁最多 20 篇。 [Netflix TechBlog](https://netflixtechblog.com/feed) · [Spotify Engineering](https://engineering.atspotify.com/feed/) · [Uber Engineering](https://www.uber.com/us/en/blog/engineering/)

另有 Hugging Face RSS、AWS Machine Learning Blog、Databricks、PyTorch、NVIDIA Blog、TLDR AI、MIT Technology Review AI、The Verge AI、TechCrunch AI、Hacker News Algolia 與指定 GitHub releases。TLDR AI 會展開至原文連結。企業工程文章須符合 AI、資料科學、資料工程、推薦系統或實驗等主題。覆蓋範圍取決於各來源提供的內容。

## Python 開發與重播

套件支援 Python 3.11 或以上。本機 Python CLI 讀取目前程序的環境變數。要用已收集的候選重現預覽，可先保存 `collect` 的 JSON，再傳給 `preview --candidates`。為收集或即時預覽指定 `--as-of` 可調整參考時間，歷史涵蓋範圍取決於來源網站。

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install '.[r2]'
feedroom collect > /tmp/feedroom-candidates.json
feedroom preview --candidates /tmp/feedroom-candidates.json
python -m unittest discover -s tests -v
node --test tests/cloudflare.test.mjs
```

原有 `python3 scripts/ai_news_collect.py` 仍可用於手動收集。其 `--mark-seen` 管理獨立的 14 日已讀紀錄。

## 選用的 Cloudflare Workers／Containers

現行排程由本機 Mac 執行，Cloudflare R2 提供圖卡儲存。Repo 保留選用的 Workers／Containers 設定。截至 v00003（2026-11-29），已核對的 Cloudflare 帳戶沒有 `feedroom-daily` Worker。

選用設定 `cloudflare.config.ts` 使用 Dockerfile 的 `runtime` target。若部署，Cron Trigger 會在每日 08:00 HKT 執行 `preview`。部署需 Cloudflare Workers Paid、Docker 和 Node.js 24.22 或同系列更新版本。用 `npm ci` 安裝指定的 CLI，再執行 `npx cf build` 檢查建置。 [Cloudflare CLI](https://developers.cloudflare.com/cf/projects/) · [Cloudflare 排程容器](https://developers.cloudflare.com/containers/examples/cron/)

`npx cf build` 只在本機建置，Docker 標籤格式為 `cloudflare-build/…/feedroom-daily-base:…`。驗證完成後，可移除確定未被容器使用的建置映像。若已移除建置輸出引用的映像，執行 `npx cf deploy --prebuilt` 前須重新建置。

如日後切換到 Cloudflare，每日純文字發佈需另備私人 R2 發佈紀錄 bucket，以及只限該 bucket 的 Object Read & Write 憑證。在 Worker Settings → Variables and Secrets 設定兩項 OpenRouter 變數、兩項 Threads 變數及 `FEEDROOM_R2_ACCOUNT_ID`、`FEEDROOM_R2_BUCKET`、`FEEDROOM_R2_ACCESS_KEY_ID`、`FEEDROOM_R2_SECRET_ACCESS_KEY`，再執行 `npx cf deploy --mode publish`。發佈歷史會保存於 `threads/<Threads account ID>.json`，跨容器休眠保留。 [Worker secrets](https://developers.cloudflare.com/workers/configuration/secrets/) · [R2 憑證](https://developers.cloudflare.com/r2/api/tokens/) · [Cloudflare 部署模式](https://developers.cloudflare.com/cf/projects/)

計劃日後切換 Cloudflare 時，可在本機首次正式發佈前把四項 R2 變數填入 `.env`，讓兩個環境沿用同一份紀錄。若本機已有 SQLite 歷史，先備份及遷移，再啟用新排程。

## 維護文件

- [專案指引](AGENTS.md)
- [架構與發佈流程](ARCHITECTURE.md)
- [變更紀錄](CHANGELOG.md)
