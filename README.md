# answerfirst [![CI](https://github.com/uppercrusteve/answerfirst/actions/workflows/ci.yml/badge.svg)](https://github.com/uppercrusteve/answerfirst/actions/workflows/ci.yml)

结论前置的 Agent 回复结构体检：离线、零依赖、确定性的 Python 3.10+ CLI/库。输入一段 Agent 回复（Markdown 或纯文本），输出可解释的结构指标、分数/等级与带行号/字符位置的告警。

> **TL;DR (English):** answerfirst is a deterministic, offline, zero-dependency Python linter for the *structure* of an agent reply. It checks whether a substantive conclusion appears in the opening paragraph, how much prose precedes the first heading/list/code/table, whether long code comes before any explanation, how long paragraphs/sentences/total prose get, whether the text is only process narration, and whether the ending offers a concrete next step or conclusion. Code fences and tables are excluded from prose metrics; code-only, table-only and one-line answers pass with an `info` note. It never judges factual correctness and never rewrites text. Exit codes: `0` pass (no warnings), `1` needs revision, `2` input error.

## 做什么

- 检查「结论是否前置」这一类**呈现结构**问题：首段有没有在阈值内给出实质结论；开头是不是寒暄/客套、重复问题、宣布计划；是不是先贴了大段代码再解释；是否通篇只有过程流水没有结论；有没有过长段落/长句/总阅读量；结尾有没有明确下一步或落点结论。
- 不判断事实正确性、不判断结论是否真的回答了问题、不自动改写、不调用 LLM、不联网。
- 输出两种格式：默认中文人类报告（每条发现带规则名、行:列、从 0 开始的字符偏移与证据）；`--json` 输出含 `score`、`grade`、`grade_label`、`verdict`、`passed`、`thresholds`、`metrics`、`findings` 的稳定 JSON。
- 退出码：`0` = 通过（没有任何 `warn`，可以只有 `info` 或没有发现）；`1` = 需改写（至少一条 `warn`）；`2` = 输入/参数错误（空输入、文件读不了、非 UTF-8、非法阈值、未知参数）。

### 规则与扣分（score = 100 − Σ warn 权重，下限 0）

| 规则 | 级别/权重 | 含义 |
|---|---|---|
| `filler_opening` | warn / 12 | 首段开头是寒暄/客套/客套式应答，把结论推后 |
| `restates_question` | warn / 12 | 开头先复述问题（"你问的是…" / "You asked…"）而不是给结论 |
| `plan_before_conclusion` | warn / 12 | 首段（或开头）先宣布计划/过程，结论在后文；首段只有计划/过程时也触发 |
| `no_conclusion` | warn / 20 | 全文只有过程/计划/寒暄/复述，没有结论、结果或下一步 |
| `lead_long` | warn / 12 | 首段超过 `--max-lead-words`（默认 80 单位） |
| `code_before_conclusion` | warn / 14 | 在任何实质结论前先出现 ≥ `--max-code-lines`（默认 8）行代码块，后面才有解释 |
| `paragraph_long` | warn / 12 | 非首段正文段落超过 `--max-paragraph-words`（默认 180 单位） |
| `sentence_long` | warn / 12 | 正文单句超过 `--max-sentence-words`（默认 60 单位），每条超长句各记一次 |
| `total_long` | warn / 12 | 总阅读量（正文段落 + 列表项，不含代码/表格）超过 `--max-total-words`（默认 1200 单位） |
| `vague_ending` | warn / 12 | 结尾段只有泛泛客套（如 "Hope this helps!" / "希望以上对你有帮助！"），且前文没有下一步/结论线索，总字数 ≥ 60 单位 |
| `missing_next_step` | warn / 12 | 长回复（总字数 ≥ 120 单位）结尾既没有明确下一步，也没有落点结论线索 |

`info` 不扣分：`short_reply`（≤6 单位且单句，按直接回答处理）、`code_only_reply`、`structured_only_reply`、`short_code_first`、`closing_pleasantry`、`generic_closer`、`no_explicit_next_step`、`unclosed_code_fence`、`no_measurable_content`。

等级：`A` ≥ 90（结论前置清晰）；`B` 75–89（基本可读，有轻度埋没）；`C` 60–74（结论被埋没，需改写）；`D` < 60（严重埋没）。所有 warn 权重 ≥ 12，所以任何一条 warn 都低于 A，且 `passed` 仅在无 warn 时为真。

## 怎么跑

零第三方依赖，Python 3.10+。在仓库根目录：

```bash
python answerfirst.py reply.md                 # 中文报告
python answerfirst.py reply.md --json          # 机读 JSON
python answerfirst.py - < reply.md             # 从 stdin 读（省略路径也读 stdin）
python answerfirst.py reply.md --max-lead-words 60 --max-paragraph-words 140 --max-sentence-words 50
python answerfirst.py reply.md --max-total-words 800 --max-code-lines 6
python -m unittest discover -s . -t . -v       # 全部 unittest（标准库，离线）
```

Windows PowerShell 可用 `Get-Content reply.md -Raw | python answerfirst.py -`。输入必须 UTF-8（可带 BOM；CRLF 会归一化为 LF）。作为库使用：`import answerfirst; answerfirst.analyze(text, max_lead_words=80)`。

## 衡量口径

- **单位（unit，"words"）**：一个拉丁/英数字词（如 `pytest`、`config.py`、`pool_size` 各 1）**或一个 CJK 汉字**（每个汉字 1，含扩展 A/兼容区）。混合中英文时相加，例如「结论：修复 `login` 超时」≈ 6 个汉字 + 1 个英文词 = 7 单位。中文有效字符指标另见 `metrics.lead.cjk_chars`，英文词数见 `english_words`。选项名沿用 `--max-*-words`，但中文按字计数，阈值已按此调保守。
- **首段**：忽略开头的标题/分隔线后，第一个正文段落；若首个非标题块是列表/代码/表格，则 `lead` 为 `null`（这些结构本身视为回答，见"诚实边界"）。首段里若出现任何 `substantive` 句，则 `lead.first_substantive_units_before` 记录它之前占用的单位数；正常前置结论为 0。
- **句子分类（`classify_sentence`，仅供启发式）**：先剥离开头客套；复述问题（"你问的是…"/"You asked…"）；计划（"Let me check…"/"我先看一下…"）；过程（第一人称/过去式叙述，如 "I checked… ran… updated…"/"我检查了…运行了…"）；其余有内容的句子算 `substantive`。过程/计划句若含强结论线索（"the cause is"/"found"/"因为"/"所以"/"结论"/"修复了" 等）则改判为 `substantive`。全过程句、无任何 `substantive` 的回复 → `no_conclusion`；首段无实质句但后文有 → 按原因报 `filler_opening` / `restates_question` / `plan_before_conclusion`。
- **首个结构块前正文距离**：`metrics.first_structural_block = {kind, line, prose_units_before}`，`kind` ∈ heading/list/code/table，取文档中第一个；`prose_units_before` 是它之前的正文字数。标题只作为结构位置记录，不作为首段正文。
- **长段/长句**：段落单位 = 段落内各句单位之和；首段用 `--max-lead-words`，其它正文段落用 `--max-paragraph-words`（不重复扣首段）。`longest_paragraph`、`longest_sentence` 记录实际最大值。列表项不计入段落长度，也不做 `sentence_long` 检查，只计入总阅读量。
- **代码/表格**：仅围栏代码块（```` ``` ```` / `~~~`，最多 3 个前导空格；未闭合则到文末）与 GFM 表格（表头 + `|---|---|` 分隔行）被识别为结构块；其内容完全不计入正文单位、段落、句子、首段或首段前距离。`metrics.code_lines` 统计代码块内非空内容行，`table_rows` 统计数据行。
- **结尾**：看最后一个有意义块。若最后正文段落只由泛泛客套组成：前一段有下一步或结论线索 → 仅 `closing_pleasantry` info；否则总单位 ≥ 60 → `vague_ending`。若最后是列表：最后两项含祈使/下一步线索（"Run…"/"下一步…"/"请…"）则 `ending.next_step=true`。否则看最后的正文段落（若其后是代码/表格，仍以这段为锚）：句首匹配下一步/行动线索 → `next_step`；含结论线索 → `conclusion_cue`（仅 `no_explicit_next_step` info）；两者都无且总单位 ≥ 120 → `missing_next_step`。
- **结尾下一步的正例线索**：句首祈使（Run/Edit/Open/Delete/Next:…；运行/修改/删除/下一步：…）、"You should…"、"Let me know if you want me to…"、"下一步：…"、"请把…"等。陈述型结论（"原因是…"/"fixed"/"passes"）也被视为有效落点，不强制每条回答都给行动项。
- **分数/等级**：`score = max(0, 100 − Σ warn.weight)`；`grade_for` 见上表。`findings` 按 `(line, column, rule)` 排序，每条含 `rule/severity/weight/line/column/offset/message/evidence`；`line/column` 从 1 开始，`offset` 是归一化（去 BOM、LF）文本中从 0 开始的 Unicode 码点索引。

## 上游

- 选题信号来自今日雷达 `radar/2026-12-24/scored.json` 的 B 档仓库 `ayghri/i-have-adhd`（MIT，★67560，描述 "A skill to stop your coding agent from burying the answer. ADHD-friendly output."；2026-12-24 GitHub API 复核 `license.spdx_id=MIT`、★67561、`pushed_at=2026-12-10T06:09:59Z`）。
- 上游是一个约束 Agent 输出风格的 skill；本仓只借「回复先给结论/别埋答案」的问题域，原创实现为离线结构检查器，不复制其 `SKILL.md`/提示词/规则/示例文本。详见 [upstream.md](upstream.md)。

## 许可

- 本仓：MIT，见 [LICENSE](LICENSE)（版权人 `answerfirst contributors`）。
- 上游 `ayghri/i-have-adhd`：MIT（仅问题域借鉴，未 vendor 代码或文档文本；无许可冲突）。
- 依赖：仅 Python 标准库，无第三方包、无网络请求、无模型调用。

## 原创

- 自写 Markdown 块解析器（围栏代码、GFM 表格、ATX 标题、有序/无序列表、引用、段落；保留行/列/字符偏移）、中英文混合计数、句界切分（英文 `.?!` 需后接空白/行尾，避免切小数 `3.14`）、句子线索分类、首段/代码前置/长段/长句/总阅读/结尾/过程流水规则、确定性评分与 JSON 输出。
- 自写 59 项 unittest（见 `tests/test_answerfirst.py`）：好答案通过、中英文、寒暄前缀/独立段、寒暄+计划、复述问题、计划前置、仅过程无结论（英文/中文/列表）、过程+结果不误报、长段/长句中英文、总阅读量、阈值覆盖、等级带、长代码先贴、短代码前置 info、代码围栏假正文/波浪线围栏/未闭合围栏、表格隔离、标题、泛泛结尾、缺下一步、结论收尾 info、动作列表结尾、JSON 字段与退出码 0/1/2、stdin/BOM/CRLF、确定性、项目文件契约等。
- 未复制上游任何提示词、示例或测试。

## 诚实边界

- 这是启发式结构 linter，不是语义理解：无法验证结论是否正确/完整/真的回答了问题；`substantive` 只是"不像寒暄/复述/计划/纯过程叙述的有内容句子"。
- 过程流水识别依赖开头线索词与结果线索词（中英文）；非常规措辞、被动语态、第三人称叙述、其他语言可能漏报或误判。`no_conclusion` 对只有第一人称过去式叙述的文本最可靠。
- 只识别围栏代码块与 GFM 表格；缩进式代码块、HTML 块、MDX、数学块、脚注可能被当作正文；建议回复使用标准围栏。引用行（`>`）按正文处理。
- 列表项不参与长句/长段检查（避免惩罚合理步骤），仅计入总阅读量；因此长句全在列表里时不会触发 `sentence_long`。以标题/列表/代码/表格开头的回复没有正文首段，不做首段寒暄/计划判定；纯代码/纯表格/标题-only 回复直接通过并给 info，不惩罚代码本身。
- 短回复（≤6 单位且单句）一律视为直接回答并通过（`short_reply` info），即使它只是一句客套或计划；这是为了避免惩罚 "Done."/"已修复。"/"好的。"。
- 结尾检查只对足够长的回复生效：`vague_ending` 需总单位 ≥ 60，`missing_next_step` 需 ≥ 120；中等长度或陈述型回答没有下一步只给 `no_explicit_next_step` info，不扣分。
- 中英文之外的其他语言只按拉丁/数字词计数，可能低估长度与线索。阈值针对典型聊天/编码助手回复，不针对长文档、论文或博客；长文可用 `--max-total-words` 等放宽。

## 误报边界

- **保守优先**：默认阈值故意宽松（首段 80 单位≈80 个汉字或 80 个英文词；非首段段落 180；单句 60；总阅读 1200；结论前代码 8 行；结尾检查 60/120）。短回复、纯代码、纯表格、以列表开头的步骤、陈述型结论收尾、结论后附大段代码/表格都不报警。
- **可能误报**：把 "Let me explain…" 当作计划（若句中没有强结论线索）；把 "Sure, the config…" 之类应答式开头当作寒暄；把 "I checked X. The cause is Y." 判为通过而把 "I checked X. Y is the answer." 判为过程前置（取决于线索词）；把 60 单位以上的纯客套结尾判为 `vague_ending`；把真实很长但结构良好的回复判为 `total_long`。误报时可用对应 `--max-*` 放宽，或把该条当建议而非缺陷。
- **可能漏报**：含蓄但正确的结论、用非常规动词的过程叙述、只把长结论放在列表项里的回复、用缩进代码/HTML 包裹的内容、其他语言。工具不判断语气好坏、不检查事实、不做改写。
- 建议在 CI/代码评审里作为结构提示（warn 让人复核），不要把退出码 1 当作内容错误或自动重写依据。同一输入输出完全确定，无随机、时间戳或环境依赖。
