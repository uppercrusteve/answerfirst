# upstream — answerfirst

## 借鉴了谁

- 上游：`ayghri/i-have-adhd`（GitHub: https://github.com/ayghri/i-have-adhd ，MIT，雷达 `radar/2026-12-24/scored.json` 记录 B 档 44.0 分、★67560、`pushedDays=13`、描述 "A skill to stop your coding agent from burying the answer. ADHD-friendly output."）。
- 2026-12-24 复核 GitHub API `repos/ayghri/i-have-adhd`：`license.spdx_id = MIT`、`stargazers_count = 67561`、`default_branch = main`、`pushed_at = 2026-12-10T06:09:59Z`、`created_at = 2026-05-13T20:42:06Z`。仅读了公开 README 与仓库元数据来确认定位和许可，未读取或复制其 `SKILL.md` / 提示词正文。

## 借鉴了什么

- 只借问题域：Agent 回复应先给结论/下一步，不要把答案埋在寒暄、铺垫、过程流水和长段落之后；上游是以 skill 规则约束模型输出。
- 本仓不是它的移植、封装或提示词分发，而是独立的确定性检查器：输入一段已经生成的回复，离线给出可解释的结构指标与告警，不改写内容、不调用模型、不接入任何 agent。

## 我们加了什么 / 原创边界

- 全部代码、阈值、正则、测试、README 均为本仓原创；未复制上游 README 示例、规则清单、`SKILL.md` 文本、测试或资产。上游 README 中的示例回复未进入本仓。
- 原创设计：Markdown 块级解析（围栏代码/表格/列表/标题/段落，代码与表格不计正文）；首段实质结论与寒暄/复述问题/计划前置判定；首个结构块前正文距离；结论前代码块长度告警；非首段长段/长句/总阅读量阈值；过程流水无结论识别；结尾下一步与泛泛客套识别；带行/列/字符偏移的中文报告与 `--json`（score/grade/verdict/findings/metrics）；0/1/2 退出码与保守误报边界文档。
- 许可：上游 MIT，本仓亦为 MIT（见 `LICENSE`，版权人 `answerfirst contributors`）。仅使用 Python 标准库；上游代码未 vendor，无许可冲突。
