# Monitoring and Research on China Coast Guard Vessel Dynamics
# 中國海警船 AIS 勤務分析

以 Global Fishing Watch（GFW）公開 AIS 資料，整理中國海警船與科研／調查船 2021-11 至 2026-11 的母港、出勤時段、重點海域（釣魚台、台灣東部、海峽中線、金門、台灣西南、東沙、南沙、黃岩島）、編隊、MMSI 切換與近期異常。

- 網頁：`index.html`（GitHub Pages）
- 資料表：`data/海警船AIS勤務分析.xlsx`
- 每日比對程式：`job/daily.py`（以 `job/baseline.json` 的各船歷史常態比對最新 AIS 事件）
- 照片：`img/`，來自 Wikimedia Commons，作者與授權標示於各船頁面
- 分析規範：[`docs/分析規範.md`](docs/分析規範.md)，說明所有海域界定、異常規則、門檻與案例特徵分數的計算方式

## 台灣漁船頁籤
台灣周邊（北緯 20–28、東經 116–126）4,546 艘有 AIS 的台灣籍漁船，以 2025-10 至 2026-10 為常態基準，比對 2026-10-06 至 11-05：GFW 判定關閉 AIS、出港後失聯（與自身常態比較）、作業漁區改變、新作業海域、異常遠離母港、停靠中國港口、進入中國 12 浬、與中國船相遇；並提供每艘船近三年（2023-10 起）各季的習慣漁區、日夜比例與可能魚種。異常以「歷年同期」（每年 9/21–11/20）為基準比對。漁具類型來自 Global Fishing Watch：「登記資料」為漁船登記資料庫申報的漁具，「GFW 模型推估」為 GFW 以 AIS 軌跡訓練的模型判讀；可能魚種為本報告依漁具、季節、日夜與漁區自行推估。漁船資料另存於 `tw.json`，開啟頁籤時載入。告警為依公開 AIS 推估的線索，未經查證，不代表任何違法或不當行為。

## 資料來源
- AIS 身分與事件：Global Fishing Watch API v3（港口停靠、海上滯留、AIS 中斷），約 72 小時延遲。GFW 資料僅限非商業用途，引用請註明：Global Fishing Watch, www.globalfishingwatch.org
- 舷號、艦名、單位：維基百科「中國海警艦艇」、Wikipedia "List of ships of the China Coast Guard"
- 最後回報（部分有 IMO 的船）：VesselFinder 公開船舶頁
- 雷達衛星船隻偵測：Global Fishing Watch Sentinel-1 SAR vessel detections（4Wings API，`public-global-sar-presence`），每 6 小時隨比對更新近 90 天；「未對上 AIS」代表雷達看得到、但沒有對上任何 AIS 的船，無法辨識船籍或是否為海警船。
- 釣魚台官方統計：日本海上保安廳「尖閣諸島周辺海域における中国海警局に所属する船舶等の動向」每月 PDF（`job/jcg_senkaku.py` 轉成 `live/jcg_senkaku.json`），用來對照本站 AIS 能看到的比例。
- 編隊與事件：台灣海巡署、日本海上保安廳與防衛省、菲律賓海警、CSIS/AMTI、SeaLight 等公開報告（整理自搜尋摘要，引用前請核對原文）

## 限制
只看得到有開 AIS 的航段；位置來自事件而非逐點航跡；「共同滯留」不等於確認的編隊；每日告警與每日新聞只在 claude.ai 的報告版本即時更新。

## 瀏覽統計
網站以 [GoatCounter](https://www.goatcounter.com) 統計瀏覽次數（各分頁分開計算），不使用 cookie、不收集個人資料。
