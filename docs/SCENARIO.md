# 近岸服务船的轴承报警谱段和转速区间的操作演示

在工程根目录对新库运行 `python3 -m service --db state/demo.sqlite3 demo`。输出逐步列出结构化响应。使用 `python3 -m service actions` 获取其余操作，`search-bearing-alarms` 是一个可单独调用的业务入口。按下表准备前置状态后，再执行该动作。

| 步骤 | 动作 | 核对字段或状态 |
| --- | --- | --- |
| 1 | `stage-bearing-index` | `edition`、`accepted` |
| 2 | `publish-bearing-index` | `edition`、`epoch` |
| 3 | `bind-vibration-exporter` | `generation` |
| 4 | `ingest-bearing-bands` | `recorded` |
| 5 | `bind-vibration-exporter` | `generation` |
| 6 | `ingest-bearing-bands` | `recorded` |
| 7 | `search-bearing-alarms` | `selected`、`epoch` |
| 8 | `record-bearing-review` | `recorded`、`item` |
| 9 | `ingest-bearing-bands` | `recorded` |
| 10 | `diagnose-current-inputs` | `violations`、`findings` |
| 11 | `search-bearing-alarms` | `selected` |
| 12 | `compare-receipt-inputs` | `repeatable_inputs` |
| 13 | `ingest-bearing-bands` | `recorded` |
| 14 | `diagnose-current-inputs` | `violations`、`findings` |
| 15 | `search-bearing-alarms` | `selected` |
| 16 | `stage-bearing-index` | `edition` |
| 17 | `publish-bearing-index` | HTTP 409 |
| 18 | `mirror-search-query` | `unsafe`、`lost` |
| 19 | `publish-bearing-index` | `edition`、`epoch` |
| 20 | `ingest-bearing-bands` | HTTP 409 |
| 21 | `sample-outcomes` | 业务成功 |
| 22 | `search-bearing-alarms` | `selected`（报警回执 patrol-a） |
| 23 | `search-bearing-alarms` | `selected`（报警回执 patrol-b） |
| 24 | `search-bearing-alarms` | `selected` 为 null（静默回执 patrol-c） |
| 25 | `search-bearing-alarms` | `selected` 为 null（静默回执 patrol-d） |
| 26 | `seal-shift-lots` | `shift`、`epoch`、`reused`（四回执四签，两位师傅各兑现一签） |
| 27 | `record-bearing-review` | HTTP 409（未开奖，静默回执仍无权登记） |
| 28 | `draw-shift-lot` | `lot`、`receipts`（开出 patrol-a 与 patrol-c） |
| 29 | `record-bearing-review` | `recorded`、`label`（抽中的 patrol-c 记为漏报） |
| 30 | `record-bearing-review` | HTTP 409（未抽中的 patrol-d 仍无权登记） |
| 31 | `sample-outcomes` | 复检样本可查到漏报及所漏阶次 |
| 32 | `stage-bearing-index` | `edition` |
| 33 | `mirror-search-query` | `reported`（旧试读凭据只覆盖 axial） |
| 34 | `publish-bearing-index` | HTTP 409（漏报未复验，阻断换版） |
| 35 | `mirror-search-query` | `reported` 含所漏阶次 lateral |
| 36 | `publish-bearing-index` | `edition`、`epoch`（补上漏报后放行） |
| 37 | `draw-shift-lot` | `reused`（凭班号重试开奖不改换签上的回执） |
| 38 | `read-shift-lots` | 封册后整本签册内容不变 |
| 39 | `read-decision-receipt` | 回查 patrol-c 当时仍未报警 |
| 40 | `activation-at` | 已生效的换版按当时代际可查 |
