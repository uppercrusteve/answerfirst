"""answerfirst 的 unittest 套件（标准库，离线，确定性）。

覆盖：好答案通过、寒暄/复述/计划前置、长代码先贴、只有过程无结论、长段/长句、
中英文、代码围栏/表格/标题不误计、结束语、阈值、JSON 与退出码。
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import answerfirst as af  # noqa: E402

CLI = ROOT / "answerfirst.py"


def run_cli(*args: str, stdin_text: str | None = None) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    return subprocess.run(
        [sys.executable, str(CLI), *args],
        input=stdin_text,
        text=True,
        encoding="utf-8",
        errors="replace",
        capture_output=True,
        cwd=str(ROOT),
        timeout=60,
        env=env,
    )


def warns(result: dict) -> list[str]:
    return [f["rule"] for f in result["findings"] if f["severity"] == "warn"]


def infos(result: dict) -> list[str]:
    return [f["rule"] for f in result["findings"] if f["severity"] == "info"]


GOOD_EN = (
    "The bug is in `auth.py`: `verifyToken` closes the shared connection twice. "
    "Delete the second `conn.close()` on line 42.\n\n"
    "1. Open `auth.py`.\n"
    "2. Remove line 42.\n"
    "3. Run `pytest -q tests/test_auth.py`.\n\n"
    "```python\n"
    "print('done')\n"
    "```\n"
)

GOOD_ZH = (
    "结论：`pytest` 失败是因为 `tests/test_api.py` 里的 fixture 重复关闭了连接；"
    "删掉第 42 行的 `conn.close()` 即可。\n\n"
    "下一步：运行 `pytest -q` 验证。\n"
)

# Neutral technical prose: declarative, no result/next-step cue words, sentences short.
NEUTRAL = (
    "The cache layer stores each response under a key derived from the URL and the user identifier. "
    "The worker pool keeps pending requests in memory until the upstream service answers. "
    "Each entry receives a timestamp so later requests may decide whether the stored copy is fresh enough for use."
)
NEUTRAL_ZH = (
    "缓存层会把每个响应保存在由地址和用户标识派生出的键下面。"
    "工作线程池会把每个待处理请求留在内存里。"
    "每个条目都会记录时间戳，供后续请求判断副本是否足够新。"
)

LEAD_LONG = (
    "The cache layer stores each response under a key derived from the URL and the user identifier. "
    * 6
    + "\n\nNext, run `pytest -q` to verify.\n"
)


def code_block(lines: int, lang: str = "python", fence: str = "```") -> str:
    body = "\n".join(f"value_{i} = compute({i})" for i in range(lines))
    return f"{fence}{lang}\n{body}\n{fence}\n"


class TestGoodReplies(unittest.TestCase):
    def test_good_english_conclusion_then_steps_and_code_passes(self):
        r = af.analyze(GOOD_EN)
        self.assertTrue(r["passed"])
        self.assertEqual(r["score"], 100.0)
        self.assertEqual(r["grade"], "A")
        self.assertEqual(r["verdict"], "pass")
        self.assertEqual(warns(r), [])
        self.assertEqual(r["metrics"]["code_lines"], 1)
        self.assertTrue(r["metrics"]["ending"]["next_step"])

    def test_good_chinese_conclusion_and_next_step_passes(self):
        r = af.analyze(GOOD_ZH)
        self.assertTrue(r["passed"])
        self.assertEqual(r["grade"], "A")
        self.assertEqual(warns(r), [])
        self.assertTrue(r["metrics"]["ending"]["next_step"])
        self.assertEqual(r["metrics"]["code_lines"], 0)

    def test_heading_before_conclusion_is_not_counted_as_prose(self):
        text = "## 结论\n\n把 `pool_size` 调到 20 即可。\n\n下一步：重启服务验证。\n"
        r = af.analyze(text)
        self.assertTrue(r["passed"], r["findings"])
        self.assertEqual(r["metrics"]["headings"], 1)
        self.assertIsNotNone(r["metrics"]["lead"])
        self.assertEqual(r["metrics"]["lead"]["line"], 3)
        self.assertEqual(r["metrics"]["first_structural_block"]["kind"], "heading")
        self.assertEqual(
            r["metrics"]["first_structural_block"]["prose_units_before"], 0
        )

    def test_conclusion_then_very_long_code_does_not_penalize_code(self):
        short = "结论：把连接池大小调到 20 即可。\n\n下一步：重启服务验证。\n"
        long = (
            "结论：把连接池大小调到 20 即可。\n\n"
            + code_block(300)
            + "\n下一步：重启服务验证。\n"
        )
        r_short, r_long = af.analyze(short), af.analyze(long)
        self.assertTrue(r_long["passed"], r_long["findings"])
        self.assertEqual(warns(r_long), [])
        self.assertEqual(r_long["metrics"]["code_lines"], 300)
        self.assertEqual(
            r_long["metrics"]["total_units"], r_short["metrics"]["total_units"]
        )
        self.assertEqual(
            r_long["metrics"]["longest_paragraph"]["units"],
            r_short["metrics"]["longest_paragraph"]["units"],
        )

    def test_code_only_reply_passes_with_info(self):
        r = af.analyze(code_block(60))
        self.assertTrue(r["passed"])
        self.assertEqual(warns(r), [])
        self.assertIn("code_only_reply", infos(r))
        self.assertEqual(r["metrics"]["code_lines"], 60)
        self.assertEqual(r["metrics"]["total_units"], 0)

    def test_table_only_reply_passes_with_info(self):
        r = af.analyze(
            "| 维度 | A | B |\n|---|---|---|\n| 成本 | 低 | 高 |\n| 延迟 | 10ms | 80ms |\n"
        )
        self.assertTrue(r["passed"])
        self.assertEqual(warns(r), [])
        self.assertIn("structured_only_reply", infos(r))
        self.assertEqual(r["metrics"]["table_rows"], 2)
        self.assertEqual(r["metrics"]["total_units"], 0)

    def test_good_reply_with_large_table_not_counted_as_prose(self):
        cells = " ".join(["verylongcellvalue"] * 80)
        text = f"结论：推荐方案 A。\n\n| 维度 | A | B |\n|---|---|---|\n| 说明 | {cells} | {cells} |\n\n下一步：按方案 A 上线。\n"
        r = af.analyze(text)
        self.assertTrue(r["passed"], r["findings"])
        self.assertEqual(r["metrics"]["table_rows"], 1)
        self.assertEqual(r["metrics"]["table_blocks"], 1)
        # only the lead sentence and the next-step sentence are prose
        lead_units = af.count_units("结论：推荐方案 A。")
        end_units = af.count_units("下一步：按方案 A 上线。")
        self.assertEqual(r["metrics"]["total_units"], lead_units + end_units)

    def test_ordered_action_steps_first_passes(self):
        text = "1. Run `pytest -q`.\n2. Remove the duplicate `close()` in `auth.py`.\n3. Re-run the suite.\n"
        r = af.analyze(text)
        self.assertTrue(r["passed"], r["findings"])
        self.assertIsNone(r["metrics"]["lead"])
        self.assertEqual(r["metrics"]["first_structural_block"]["kind"], "list")
        self.assertTrue(r["metrics"]["ending"]["next_step"])

    def test_process_then_result_in_same_paragraph_passes(self):
        text = "I checked the logs and ran the test suite. The cause is a duplicate connection close; removing line 42 fixes it."
        r = af.analyze(text)
        self.assertTrue(r["passed"], r["findings"])
        self.assertEqual(warns(r), [])

    def test_closing_pleasantry_after_next_step_is_only_info(self):
        text = "结论：把连接池调到 20。\n\n下一步：运行 `pytest -q` 验证。\n\nHope this helps!\n"
        r = af.analyze(text)
        self.assertTrue(r["passed"], r["findings"])
        self.assertIn("closing_pleasantry", infos(r))
        self.assertEqual(r["metrics"]["ending"]["generic_closer"], True)
        self.assertTrue(r["metrics"]["ending"]["next_step"])

    def test_direct_modal_answer_is_not_treated_as_filler(self):
        text = "当然可以，但需要先备份数据库。\n\n下一步：先运行 `pg_dump` 备份，再执行迁移。\n"
        r = af.analyze(text)
        self.assertTrue(r["passed"], r["findings"])
        self.assertEqual(warns(r), [])


class TestOpeningIssues(unittest.TestCase):
    def test_filler_greeting_english_warns(self):
        r = af.analyze(
            "Great question! The bug is in `auth.py` because the connection is closed twice. Remove line 42."
        )
        self.assertFalse(r["passed"])
        self.assertEqual(r["verdict"], "revise")
        self.assertEqual(r["grade"], "B")
        self.assertEqual(r["score"], 88.0)
        self.assertEqual(warns(r), ["filler_opening"])
        f = next(f for f in r["findings"] if f["rule"] == "filler_opening")
        self.assertEqual((f["line"], f["column"], f["offset"]), (1, 1, 0))
        self.assertEqual(f["weight"], 12)

    def test_filler_prefix_before_conclusion_chinese_warns(self):
        r = af.analyze("好的，结论是测试失败由缓存未清理导致，删掉缓存目录即可。")
        self.assertFalse(r["passed"])
        self.assertEqual(warns(r), ["filler_opening"])
        self.assertEqual(r["score"], 88.0)

    def test_filler_only_lead_paragraph_then_conclusion_warns(self):
        r = af.analyze("好的！\n\n原因是连接池配置过小，把 `pool_size` 调到 20 即可。")
        self.assertFalse(r["passed"])
        self.assertEqual(warns(r), ["filler_opening"])
        f = next(f for f in r["findings"] if f["rule"] == "filler_opening")
        self.assertEqual(f["line"], 1)

    def test_filler_and_plan_both_reported(self):
        r = af.analyze(
            "Sure! Let me check it.\n\nThe bug is a typo in config.py line 8; change the port."
        )
        self.assertFalse(r["passed"])
        self.assertEqual(sorted(warns(r)), ["filler_opening", "plan_before_conclusion"])
        self.assertEqual(r["score"], 76.0)
        self.assertEqual(r["grade"], "B")
        by_rule = {f["rule"]: f for f in r["findings"] if f["severity"] == "warn"}
        self.assertEqual(by_rule["filler_opening"]["offset"], 0)
        self.assertEqual(by_rule["plan_before_conclusion"]["offset"], 6)

    def test_repeats_question_then_conclusion_chinese_warns(self):
        r = af.analyze(
            "你问的是为什么测试会失败。原因是 fixture 重复关闭了连接，删掉第 42 行即可。"
        )
        self.assertFalse(r["passed"])
        self.assertEqual(warns(r), ["restates_question"])
        f = next(f for f in r["findings"] if f["rule"] == "restates_question")
        self.assertEqual((f["line"], f["offset"]), (1, 0))

    def test_repeats_question_english_warns(self):
        r = af.analyze(
            "You asked why the tests fail. The fixture closes the shared connection twice, so remove line 42."
        )
        self.assertFalse(r["passed"])
        self.assertEqual(warns(r), ["restates_question"])

    def test_plan_before_conclusion_english_warns(self):
        r = af.analyze(
            "Let me take a look at the code.\n\nThe bug is a typo in `config.py` line 8; change `port = 5432` to `5433`."
        )
        self.assertFalse(r["passed"])
        self.assertEqual(warns(r), ["plan_before_conclusion"])
        f = next(f for f in r["findings"] if f["rule"] == "plan_before_conclusion")
        self.assertEqual(f["line"], 1)

    def test_plan_before_conclusion_chinese_warns(self):
        r = af.analyze(
            "我先看一下代码。\n\n原因是端口写错了，把 `config.py` 第 8 行的 5432 改成 5433 即可。"
        )
        self.assertFalse(r["passed"])
        self.assertEqual(warns(r), ["plan_before_conclusion"])

    def test_lead_over_limit_warns_and_threshold_override_passes(self):
        r = af.analyze(LEAD_LONG)
        self.assertFalse(r["passed"])
        self.assertEqual(warns(r), ["lead_long"])
        self.assertEqual(r["metrics"]["lead"]["units"], 102)
        r2 = af.analyze(LEAD_LONG, max_lead_words=200)
        self.assertTrue(r2["passed"], r2["findings"])
        self.assertEqual(r2["thresholds"]["max_lead_words"], 200)


class TestProcessOnly(unittest.TestCase):
    def test_process_only_english_no_conclusion_warns(self):
        text = (
            "I checked the logs and ran the test suite. I then reviewed the configuration files. "
            "I updated the dependency lock file and restarted the worker process."
        )
        r = af.analyze(text)
        self.assertFalse(r["passed"])
        self.assertEqual(warns(r), ["no_conclusion"])
        self.assertEqual(r["score"], 80.0)
        self.assertEqual(r["grade"], "B")

    def test_process_only_chinese_no_conclusion_warns(self):
        text = "我先检查了日志，然后运行了测试，接着查看了配置，最后更新了依赖锁文件并重启了工作进程。"
        r = af.analyze(text)
        self.assertFalse(r["passed"])
        self.assertEqual(warns(r), ["no_conclusion"])

    def test_process_only_bullet_list_warns(self):
        text = (
            "- Checked the logs.\n- Ran the test suite.\n"
            "- Updated the configuration file.\n- Restarted the worker process.\n"
        )
        r = af.analyze(text)
        self.assertFalse(r["passed"])
        self.assertEqual(warns(r), ["no_conclusion"])
        self.assertEqual(r["metrics"]["first_structural_block"]["kind"], "list")

    def test_process_plus_result_is_not_flagged_as_process_only(self):
        for text in (
            "I checked the logs and ran the test suite. The cause is a duplicate connection close; removing line 42 fixes it.",
            "我检查了日志并运行了测试，发现原因是 fixture 重复关闭了连接，删掉第 42 行即可。",
        ):
            with self.subTest(text=text[:20]):
                r = af.analyze(text)
                self.assertNotIn("no_conclusion", warns(r), r["findings"])


class TestLengthThresholds(unittest.TestCase):
    def test_long_nonlead_paragraph_english_warns(self):
        text = (
            "结论：缓存实现需要拆分。\n\n"
            + (NEUTRAL + " ") * 4
            + "\n\nNext, run `pytest -q` to verify.\n"
        )
        r = af.analyze(text)
        self.assertFalse(r["passed"])
        self.assertEqual(warns(r), ["paragraph_long"])
        self.assertGreater(
            r["metrics"]["longest_paragraph"]["units"], af.DEFAULT_MAX_PARAGRAPH_WORDS
        )
        r2 = af.analyze(text, max_paragraph_words=500)
        self.assertTrue(r2["passed"], r2["findings"])

    def test_long_nonlead_paragraph_chinese_warns(self):
        text = (
            "结论：缓存实现需要拆分。\n\n"
            + ("缓存层会保存每个响应。" * 30)
            + "\n\n下一步：运行 `pytest -q` 验证。\n"
        )
        r = af.analyze(text)
        self.assertFalse(r["passed"])
        self.assertEqual(warns(r), ["paragraph_long"])
        self.assertGreater(
            r["metrics"]["longest_paragraph"]["units"], af.DEFAULT_MAX_PARAGRAPH_WORDS
        )
        r2 = af.analyze(text, max_paragraph_words=500)
        self.assertTrue(r2["passed"], r2["findings"])

    def test_long_sentence_english_warns(self):
        long_sentence = (
            "This single sentence keeps adding one short clause after another while the worker pool waits for every "
            "pending request to finish before it finally returns a response to the waiting caller and then repeats the "
            "whole operation again without any delay or backoff whatsoever so the queue keeps growing until the memory "
            "limit is reached and the process is restarted by the supervisor and it ends here."
        )
        text = (
            "The cause is a stale key in the cache, and the fix is to clear it now.\n\n"
            + long_sentence
            + "\n\nNext, run `pytest -q` to verify.\n"
        )
        r = af.analyze(text)
        self.assertFalse(r["passed"])
        self.assertEqual(warns(r), ["sentence_long"])
        self.assertGreater(
            r["metrics"]["longest_sentence"]["units"], af.DEFAULT_MAX_SENTENCE_WORDS
        )
        r2 = af.analyze(text, max_sentence_words=100)
        self.assertTrue(r2["passed"], r2["findings"])

    def test_long_sentence_chinese_warns(self):
        long_sentence = (
            "缓存层会把每个响应保存在由地址和用户标识派生出的键下面同时工作线程池会把每个待处理请求一直留在内存里"
            "直到上游服务返回响应或者配置的超时时间到期然后它会从头重试整个操作而且没有任何退避策略并且记录大量重复日志。"
        )
        text = (
            "结论：缓存实现需要拆分。\n\n"
            + long_sentence
            + "\n\n下一步：运行 `pytest -q` 验证。\n"
        )
        r = af.analyze(text)
        self.assertFalse(r["passed"])
        self.assertEqual(warns(r), ["sentence_long"])
        self.assertGreater(
            r["metrics"]["longest_sentence"]["units"], af.DEFAULT_MAX_SENTENCE_WORDS
        )
        r2 = af.analyze(text, max_sentence_words=300)
        self.assertTrue(r2["passed"], r2["findings"])

    def test_total_reading_limit_can_be_tuned(self):
        text = (
            "结论：缓存实现需要拆分。\n\n"
            + (NEUTRAL + " ") * 2
            + "\n\nNext, run `pytest -q` to verify.\n"
        )
        self.assertTrue(af.analyze(text)["passed"])
        r = af.analyze(text, max_total_words=50)
        self.assertFalse(r["passed"])
        self.assertEqual(warns(r), ["total_long"])
        self.assertEqual(r["score"], 88.0)

    def test_grade_bands_and_minimum_warn_weight(self):
        cases = [
            (100, "A"),
            (90, "A"),
            (89.9, "B"),
            (75, "B"),
            (74.9, "C"),
            (60, "C"),
            (59.9, "D"),
            (0, "D"),
        ]
        for score, grade in cases:
            with self.subTest(score=score):
                self.assertEqual(af.grade_for(score), grade)
        for rule, weight in af.WEIGHTS.items():
            with self.subTest(rule=rule):
                self.assertGreaterEqual(weight, 12)


class TestCodeAndMarkdown(unittest.TestCase):
    def test_long_code_first_then_explanation_warns(self):
        text = (
            code_block(12)
            + "\nThe cause is that the fixture closes the shared connection twice. Remove line 42.\n"
        )
        r = af.analyze(text)
        self.assertFalse(r["passed"])
        self.assertEqual(warns(r), ["code_before_conclusion"])
        f = next(f for f in r["findings"] if f["rule"] == "code_before_conclusion")
        self.assertEqual((f["line"], f["column"]), (1, 1))
        self.assertEqual(r["score"], 86.0)
        self.assertIsNone(r["metrics"]["lead"])

    def test_short_code_first_then_explanation_passes_with_info(self):
        text = "```bash\npytest -q\n```\n\nThe suite passes now; the duplicate close in `auth.py` was the cause.\n"
        r = af.analyze(text)
        self.assertTrue(r["passed"], r["findings"])
        self.assertIn("short_code_first", infos(r))
        self.assertEqual(r["metrics"]["code_lines"], 1)
        self.assertEqual(warns(r), [])

    def test_code_fence_content_is_never_counted_as_prose(self):
        fake_prose = "好的，我先看看你的代码。\n\n" + (
            "这是一段非常长的假正文，结论被埋在代码里。" * 80
        )
        text = (
            "结论：直接删除第 42 行。\n\n```markdown\n"
            + fake_prose
            + "\n```\n\n下一步：运行 `pytest -q` 验证。\n"
        )
        r = af.analyze(text)
        self.assertTrue(r["passed"], r["findings"])
        expected = af.count_units("结论：直接删除第 42 行。") + af.count_units(
            "下一步：运行 `pytest -q` 验证。"
        )
        self.assertEqual(r["metrics"]["total_units"], expected)
        self.assertEqual(
            r["metrics"]["code_lines"],
            len([ln for ln in fake_prose.splitlines() if ln.strip()]),
        )
        self.assertEqual(warns(r), [])

    def test_tilde_fence_is_also_ignored(self):
        text = (
            "结论：删除第 42 行即可。\n\n~~~text\n"
            + ("Conclusion buried? " * 200)
            + "\n~~~\n\n下一步：运行测试。\n"
        )
        r = af.analyze(text)
        self.assertTrue(r["passed"], r["findings"])
        self.assertEqual(r["metrics"]["code_lines"], 1)
        self.assertEqual(
            r["metrics"]["total_units"],
            af.count_units("结论：删除第 42 行即可。")
            + af.count_units("下一步：运行测试。"),
        )

    def test_unclosed_fence_is_treated_as_code_and_reported_as_info(self):
        text = "结论：把连接池调到 20。\n\n```python\n" + "\n".join(
            f"x{i} = {i}" for i in range(20)
        )
        r = af.analyze(text)
        self.assertTrue(r["passed"], r["findings"])
        self.assertIn("unclosed_code_fence", infos(r))
        self.assertEqual(r["metrics"]["code_lines"], 20)
        self.assertEqual(
            r["metrics"]["total_units"], af.count_units("结论：把连接池调到 20。")
        )

    def test_heading_only_reply_is_info_pass(self):
        r = af.analyze("# 结论\n")
        self.assertTrue(r["passed"])
        self.assertIn("structured_only_reply", infos(r))
        self.assertEqual(r["metrics"]["headings"], 1)
        self.assertEqual(r["metrics"]["total_units"], 0)

    def test_table_between_conclusion_and_next_step_is_skipped(self):
        text = "## 结论\n\n推荐方案 A，两个方案对比如下。\n\n| 维度 | A | B |\n|---|---|---|\n| 成本 | 低 | 高 |\n| 延迟 | 10ms | 80ms |\n\n下一步：按方案 A 上线。\n"
        r = af.analyze(text)
        self.assertTrue(r["passed"], r["findings"])
        self.assertEqual(r["metrics"]["lead"]["line"], 3)
        self.assertEqual(r["metrics"]["table_rows"], 2)
        self.assertEqual(warns(r), [])


class TestEnding(unittest.TestCase):
    def test_vague_ending_english_warns_when_long(self):
        text = (
            "Three files are involved in this change.\n\n"
            + NEUTRAL
            + " The tests cover each branch separately.\n\nHope this helps!\n"
        )
        r = af.analyze(text)
        self.assertFalse(r["passed"])
        self.assertEqual(warns(r), ["vague_ending"])
        self.assertTrue(r["metrics"]["ending"]["generic_closer"])
        self.assertGreaterEqual(r["metrics"]["total_units"], 60)

    def test_vague_ending_chinese_warns_when_long(self):
        text = (
            "这次改动涉及三个文件。\n\n"
            + (NEUTRAL_ZH + " ") * 2
            + "\n\n希望以上对你有帮助！\n"
        )
        r = af.analyze(text)
        self.assertFalse(r["passed"])
        self.assertEqual(warns(r), ["vague_ending"])
        self.assertEqual(r["metrics"]["ending"]["kind"], "closer")

    def test_short_reply_with_pleasantry_is_only_info(self):
        r = af.analyze("The port is 5433.\n\nHope this helps!\n")
        self.assertTrue(r["passed"])
        self.assertIn("generic_closer", infos(r))

    def test_long_reply_without_next_step_or_conclusion_warns(self):
        text = (
            "Three files are involved in this change.\n\n"
            + (NEUTRAL + " ") * 3
            + "\n\nThe configuration file remains in the repository for future reference.\n"
        )
        r = af.analyze(text)
        self.assertFalse(r["passed"])
        self.assertEqual(warns(r), ["missing_next_step"])
        self.assertGreaterEqual(r["metrics"]["total_units"], 120)
        self.assertFalse(r["metrics"]["ending"]["next_step"])
        self.assertFalse(r["metrics"]["ending"]["conclusion_cue"])

    def test_long_reply_with_next_step_passes(self):
        text = (
            "Three files are involved in this change.\n\n"
            + (NEUTRAL + " ") * 3
            + "\n\nNext, run `pytest -q` to verify.\n"
        )
        r = af.analyze(text)
        self.assertTrue(r["passed"], r["findings"])
        self.assertTrue(r["metrics"]["ending"]["next_step"])
        self.assertEqual(warns(r), [])

    def test_conclusion_ending_without_action_is_only_info(self):
        text = "The tests failed because the fixture closes the shared connection twice.\n\n"
        r = af.analyze(text)
        self.assertTrue(r["passed"], r["findings"])
        self.assertIn("no_explicit_next_step", infos(r))
        self.assertTrue(r["metrics"]["ending"]["conclusion_cue"])

    def test_action_list_at_end_counts_as_next_step(self):
        text = (
            "结论：连接被重复关闭，需要改 `auth.py`。\n\n"
            + "1. Remove line 42.\n2. Run `pytest -q` to verify.\n"
        )
        r = af.analyze(text)
        self.assertTrue(r["passed"], r["findings"])
        self.assertEqual(r["metrics"]["ending"]["kind"], "list")
        self.assertTrue(r["metrics"]["ending"]["next_step"])


class TestCliAndIo(unittest.TestCase):
    def test_json_output_and_exit_codes(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            good = d / "good.md"
            bad = d / "bad.md"
            empty = d / "empty.md"
            binary = d / "binary.md"
            good.write_text(GOOD_EN, encoding="utf-8")
            bad.write_text(
                "Great question! The bug is a typo in config.py line 8.",
                encoding="utf-8",
            )
            empty.write_text("  \n\t\n", encoding="utf-8")
            binary.write_bytes(b"\xff\xfe\x00\x80bad")

            p_good = run_cli("--json", str(good))
            self.assertEqual(p_good.returncode, 0, p_good.stderr)
            data = json.loads(p_good.stdout)
            for key in (
                "score",
                "grade",
                "findings",
                "metrics",
                "thresholds",
                "verdict",
                "passed",
            ):
                self.assertIn(key, data)
            self.assertEqual(
                (data["score"], data["grade"], data["verdict"]), (100.0, "A", "pass")
            )

            p_bad = run_cli("--json", str(bad))
            self.assertEqual(p_bad.returncode, 1, p_bad.stderr)
            data_bad = json.loads(p_bad.stdout)
            self.assertEqual(warns(data_bad), ["filler_opening"])
            self.assertEqual(data_bad["grade"], "B")

            p_empty = run_cli(str(empty))
            self.assertEqual(p_empty.returncode, 2)
            self.assertIn("输入为空", p_empty.stderr)

            p_missing = run_cli(str(d / "missing.md"))
            self.assertEqual(p_missing.returncode, 2)
            self.assertIn("读不了输入", p_missing.stderr)

            p_binary = run_cli(str(binary))
            self.assertEqual(p_binary.returncode, 2)
            self.assertIn("UTF-8", p_binary.stderr)

    def test_stdin_dash_and_default_stdin(self):
        p1 = run_cli("--json", "-", stdin_text=GOOD_ZH)
        self.assertEqual(p1.returncode, 0, p1.stderr)
        self.assertEqual(json.loads(p1.stdout)["verdict"], "pass")
        p2 = run_cli("--json", stdin_text=GOOD_ZH)
        self.assertEqual(p2.returncode, 0, p2.stderr)
        self.assertEqual(json.loads(p2.stdout)["grade"], "A")

    def test_threshold_flags_change_verdict(self):
        p_default = run_cli("--json", "-", stdin_text=LEAD_LONG)
        self.assertEqual(p_default.returncode, 1)
        self.assertIn("lead_long", warns(json.loads(p_default.stdout)))
        p_loose = run_cli(
            "--json", "--max-lead-words", "200", "-", stdin_text=LEAD_LONG
        )
        self.assertEqual(p_loose.returncode, 0, p_loose.stderr)
        data = json.loads(p_loose.stdout)
        self.assertEqual(data["thresholds"]["max_lead_words"], 200)
        self.assertTrue(data["passed"])

    def test_invalid_thresholds_and_unknown_flags_exit_2(self):
        p = run_cli("--max-lead-words", "0", "-", stdin_text=GOOD_EN)
        self.assertEqual(p.returncode, 2)
        self.assertIn("必须为正整数", p.stderr)
        p2 = run_cli("--max-paragraph-words", "-3", "-", stdin_text=GOOD_EN)
        self.assertEqual(p2.returncode, 2)
        p3 = run_cli("--no-such-flag")
        self.assertEqual(p3.returncode, 2)
        p4 = run_cli("-", stdin_text="")
        self.assertEqual(p4.returncode, 2)

    def test_human_report_is_chinese_with_locations(self):
        p = run_cli(
            "-", stdin_text="Great question! The bug is a typo in config.py line 8."
        )
        self.assertEqual(p.returncode, 1)
        out = p.stdout
        self.assertIn("需改写", out)
        self.assertIn("filler_opening", out)
        self.assertIn("行 1:1", out)
        self.assertIn("字符 0", out)
        self.assertIn("提示", out)
        self.assertNotRegex(out, r"[A-Za-z]:\\")

    def test_version_exits_zero(self):
        p = run_cli("--version")
        self.assertEqual(p.returncode, 0)
        self.assertIn("answerfirst", p.stdout)
        self.assertIn(af.__version__, p.stdout)

    def test_analyze_is_deterministic_and_json_serializable(self):
        r1 = af.analyze(GOOD_EN)
        r2 = af.analyze(GOOD_EN)
        self.assertEqual(r1, r2)
        blob = json.dumps(r1, ensure_ascii=False, sort_keys=True)
        self.assertEqual(blob, json.dumps(r2, ensure_ascii=False, sort_keys=True))
        self.assertIn("score", r1)
        self.assertIn("grade", r1)
        self.assertIsInstance(r1["findings"], list)

    def test_bom_and_crlf_normalize_to_same_result(self):
        lf = af.analyze(GOOD_EN)
        crlf = af.analyze("\ufeff" + GOOD_EN.replace("\n", "\r\n"))
        self.assertEqual(lf, crlf)

    def test_empty_string_analyze_is_info_pass_but_cli_is_input_error(self):
        r = af.analyze("   \n")
        self.assertTrue(r["passed"])
        self.assertIn("no_measurable_content", infos(r))
        p = run_cli("-", stdin_text="   \n")
        self.assertEqual(p.returncode, 2)


class TestUnitsAndParser(unittest.TestCase):
    def test_count_units_mixed_latin_and_cjk(self):
        d = af.count_detail("结论：修复 `login` 超时，涉及 `pool_size=20`。")
        self.assertEqual(d["cjk_chars"], 8)  # 结论修复超时涉及
        self.assertGreaterEqual(d["english_words"], 3)
        self.assertEqual(d["units"], d["cjk_chars"] + d["english_words"])
        self.assertEqual(af.count_units(""), 0)
        self.assertEqual(af.count_units("！！？？……"), 0)

    def test_sentence_splitter_handles_both_languages_and_decimals(self):
        parts = [
            p[2]
            for p in af.split_sentences("Version 3.14 is out! 下一步：升级。Right?")
        ]
        self.assertEqual(parts, ["Version 3.14 is out!", "下一步：升级。", "Right?"])

    def test_metrics_expose_structural_positions(self):
        r = af.analyze(GOOD_EN)
        m = r["metrics"]
        self.assertEqual(m["first_structural_block"]["kind"], "list")
        self.assertEqual(m["first_structural_block"]["line"], 3)
        self.assertGreater(m["first_structural_block"]["prose_units_before"], 0)
        self.assertEqual(m["lead"]["line"], 1)
        self.assertEqual(m["lead"]["first_substantive_units_before"], 0)
        self.assertEqual(m["paragraphs"], 1)
        self.assertEqual(m["list_items"], 3)
        self.assertEqual(m["code_blocks"], 1)
        self.assertEqual(m["table_blocks"], 0)
        for key in ("longest_paragraph", "longest_sentence", "ending"):
            self.assertIn(key, m)
        self.assertEqual(r["findings"], [])


class TestProjectFiles(unittest.TestCase):
    def test_readme_has_required_sections_and_badge(self):
        text = (ROOT / "README.md").read_text(encoding="utf-8")
        for sec in (
            "做什么",
            "怎么跑",
            "上游",
            "许可",
            "原创",
            "衡量口径",
            "诚实边界",
            "误报边界",
        ):
            self.assertIn(sec, text, sec)
        self.assertIn("TL;DR", text)
        self.assertIn("badge.svg", text)
        self.assertIn("MIT", text)
        self.assertGreater(len(text), 600)
        self.assertNotRegex(text, r"[A-Za-z]:\\")

    def test_ci_workflow_contract(self):
        ci = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
        for token in (
            '"3.10"',
            '"3.12"',
            '"3.13"',
            "contents: read",
            "timeout-minutes:",
            "concurrency:",
            "unittest discover -s . -t .",
        ):
            self.assertIn(token, ci, token)
        self.assertIn("pull_request", ci)
        self.assertIn("push", ci)

    def test_license_and_upstream_record(self):
        lic = (ROOT / "LICENSE").read_text(encoding="utf-8")
        self.assertTrue(lic.startswith("MIT License"))
        self.assertIn("Permission is hereby granted", lic)
        up = (ROOT / "upstream.md").read_text(encoding="utf-8")
        self.assertIn("ayghri/i-have-adhd", up)
        self.assertIn("MIT", up)
        self.assertIn("原创", up)


if __name__ == "__main__":
    unittest.main(verbosity=2)
