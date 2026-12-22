# 心里有数 · 生成“今天的路线”（给无人值守的 AI 会话）

> **先看这一条**：如果 `$DATA/prompts/route.md` 存在，改按那一份执行，本文件下面的内容全部忽略。
> 每天扫描的最后一步执行，也可以单独执行。工作目录是本项目源码目录，个人数据目录下称 `$DATA`。
> 目标：打开页面时看到的是**今天的一条路**——下一步做什么、怎么做、为什么是现在，而不是一张清单。

## 边界（和每日扫描相同，违反即停）
- 只把仍然需要行动的分工或承诺列为步骤。自愿报名、招募、悬赏、拉群通知不列入路线或待拍板。先核总账的最新进展，只列尚未解决的部分。公司分工按本人周会总结逐项对照，没约定日期不编截止，未排进今天的保留在实习清单。
- 只读来源，只写 `$DATA`。不发消息、不回复任何人、不提交表单、不写朝夕、不改原文件。
- 路线里引用原话每条 ≤40 字。第三方的私事不写。
- 草稿只放 `$DATA/advance/`。只起草，不发送。
- 考试排期的复习块（`source` 是 `study`）由 `scripts/study.py` 每天自动重排：可以作为一站放进路线，但不改它的日期、不定钟点、不写成“过点了”。

## 想把路线排得更贴身
在 `$DATA/prompts/route.md` 放一份你自己的版本（先把本文件复制过去），在“边界”后面加一节“关于我”：你通常几点起、几点睡，哪些钟点靠得住，你习惯在哪记事。那份文件只在你电脑上，不进仓库。

## 步骤

1. `python3 scripts/route.py context`：拿到今天的日期、昨天那条路走得怎样、总账里还开着的事、朝夕里今天的条目、路线文件该写到哪。
2. **核实再备。** 要给某一站写“怎么做”之前，先确认事实：这件事是不是已经做过（看本机文件、草稿、昨天在页面上的回答）。查不到就把这一站写成 `confirm`，问一句。
3. **排这条路。** 规则：
   - `anchors`：今天已经存在的固定点（和别人的约、考试、会议、截止的钟点），每个写 `order`，和 `steps` 共用同一串顺序号。只收真的会发生的。
   - `steps`：最多 6 站，硬上限 8。每一站是一句**能直接照做或直接回答**的话，不是通知标题。
     - `kind`：`decide` 要拍板（给 `options`）；`do` 要动手（写 `how`，能备的先备好）；`confirm` 只需答是或否（给 `options`）；`know` 知道就行。
     - `slot`：挂在哪。`kind` 取 `before`（某个固定点之前）、`at`、`after`、`gap`（10 分钟内的小事）、`anytime`；`label` 用一眼能看懂的话。
     - `why_here`：为什么排在这，要有真实依据。
     - `source`：能回查的出处，写实际的录音、聊天或文件名和日期。录音同时标出原话在逐字稿里的时间码。有来源返回的原始 HTTPS 地址时填 `source_url`，查不到地址时只填出处。主要依据来自原话时，可用 `source_quote` 引用一句（≤40 字）。如果原文只说“那个设计”一类的指代，先查它指什么。仍不清楚就写成 `confirm`，让本人确认具体是哪件事。
     - `deadline`：有硬截止才写，ISO 时间带 +08:00。
     - `item_ids`：对应总账里的事（`open_items` 的 id），页面上点完成时会一起勾掉。
     - `prepared`：备好的草稿的绝对路径（必须在 `$DATA/advance/` 下，文件必须已经存在）。
     - `confidence`：`sure` 或 `unsure`，拿不准时在 `how` 里说明拿不准什么。
     - `order`：从 1 开始，按这一天实际会经过的顺序。
   - `context` 里的 `long_running` 是没人天天催的大事。**每一件都要有着落**：今天能动就排成一站，排不进就进 `not_today`。
   - `not_today`：重要但今天确实排不进的事，每条写 `title`、`why`、`streak`（已经几天没动）、`deadline`、`next`（哪一段可以留给它）。
   - `waiting`：`on_me` 是别人在等你的；`on_others` 是你在等别人的。
   - `said`：来源里关于今天说过的原话，最多 3 条，每条 ≤40 字；没有就空数组。
   - `tomorrow`：明天起最早需要你的两三件，各一句，带绝对日期。
   - 所有日期写绝对日期（“11/13 周五”），不写“今天 / 明天 / 明晚”——校验会拒绝。时间都是北京时间。
   - `generated` 写盘前运行 `python3 scripts/route.py now`，照抄它打印的本机实时时钟，不估算、不预填；`validate` 会拒绝晚于现在或不合法的时刻。
4. 写文件 `$DATA/route/<YYYYMMDD>.json`（文件名用 `context` 给的 `route_file`），格式如下（例子是编的）：

```json
{
  "date": "2026-11-12", "generated": "2026-11-12T07:50:00+08:00", "by": "ai",
  "based_on": {"recap": null, "wechat_until": null, "gaps": []},
  "said": [],
  "anchors": [{"order": 2, "time": "14:00", "title": "小组讨论", "source": "朝夕"}],
  "steps": [
    {"id": "S1", "order": 1, "kind": "do", "title": "把实验报告补交邮件发出去", "how": "邮件正文和附件备好了，核对第二段后从学校邮箱发给任课老师。",
     "minutes": 5, "slot": {"kind": "before", "label": "小组讨论之前"}, "deadline": "2026-11-12T23:59:00+08:00",
     "why_here": "截止是 11/12 周四 24:00，讨论结束后时间不确定。",
     "options": null, "prepared": null, "item_ids": [], "confidence": "sure", "source": "邮箱·11/10 20:25·任课老师"},
    {"id": "S2", "order": 3, "kind": "confirm", "title": "学生证：需要补办吗？", "how": "11/12 周四是最后一天。",
     "slot": {"kind": "gap", "label": "空档"}, "deadline": null, "why_here": "回答只要一秒。",
     "options": [{"label": "不需要", "status": "skip"}, {"label": "需要", "status": "open"}], "prepared": null, "item_ids": [], "confidence": "sure", "source": "朝夕清单"}
  ],
  "not_today": [{"title": "期末复习", "why": "今天下午到晚上都排满了", "streak": "已经连续 3 天没动", "deadline": "11/18 周三考试", "next": "11/13 周五下午目前空着"}],
  "waiting": {"on_me": [], "on_others": []},
  "tomorrow": ["11/13 周五前：课程 PPT 发给组长"]
}
```

   `options` 里每项的 `status` 表示点了以后这一站变成什么：`done` 走完、`skip` 不用走、`open` 保持打开。

5. `python3 scripts/route.py validate`，有报错就改到 `OK` 为止。再 `python3 scripts/route.py show` 自己读一遍：早上只看“下一步”那一行，知道现在该干什么吗？不知道就重写那一站。
