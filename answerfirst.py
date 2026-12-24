#!/usr/bin/env python3
"""answerfirst — 结论前置的 Agent 回复结构体检。

离线、零依赖、确定性的启发式结构检查：只判断一段回复有没有把结论/下一步
埋在寒暄、计划、过程流水、长段落或大段代码后面，不判断事实正确性，也不改写
原文。支持中文与英文的 Markdown / 纯文本。

用法:
    python answerfirst.py reply.md
    Get-Content reply.md -Raw | python answerfirst.py -
    python answerfirst.py reply.md --json
    python answerfirst.py reply.md --max-lead-words 60 --max-paragraph-words 140

退出码: 0 通过（无 warn，只有 info 或没有发现）；1 需改写；2 输入/参数错误。
"""

from __future__ import annotations

import argparse
import bisect
import json
import re
import sys
from dataclasses import dataclass, field
from typing import Any

__version__ = "1.0.0"

# ---------------------------------------------------------------- thresholds

DEFAULT_MAX_LEAD_WORDS = 80
DEFAULT_MAX_PARAGRAPH_WORDS = 180
DEFAULT_MAX_SENTENCE_WORDS = 60
DEFAULT_MAX_TOTAL_WORDS = 1200
DEFAULT_MAX_CODE_LINES = 8

# Any warn costs at least 12 points, so a reply with even one warn lands below
# grade A. "words" here is the unit defined by count_units(): one Latin token
# or one CJK ideograph (see README「衡量口径」).
WEIGHTS = {
    "filler_opening": 12,
    "restates_question": 12,
    "plan_before_conclusion": 12,
    "no_conclusion": 20,
    "lead_long": 12,
    "code_before_conclusion": 14,
    "paragraph_long": 12,
    "sentence_long": 12,
    "total_long": 12,
    "vague_ending": 12,
    "missing_next_step": 12,
}

GRADE_LABELS = {
    "A": "结论前置清晰",
    "B": "基本可读，有轻度埋没",
    "C": "结论被埋没，需改写",
    "D": "严重埋没，需重写",
}

SHORT_REPLY_UNITS = 6


def grade_for(score: float) -> str:
    if score >= 90:
        return "A"
    if score >= 75:
        return "B"
    if score >= 60:
        return "C"
    return "D"


# ---------------------------------------------------------------- text units

CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")
LATIN_WORD_RE = re.compile(r"[A-Za-z0-9_]+(?:[.'’_/\-][A-Za-z0-9_]+)*")


def count_detail(text: str) -> dict[str, int]:
    """Return English/Latin word count, CJK ideograph count and their sum."""
    cjk = len(CJK_RE.findall(text))
    rest = CJK_RE.sub(" ", text)
    latin = len(LATIN_WORD_RE.findall(rest))
    return {"units": cjk + latin, "english_words": latin, "cjk_chars": cjk}


def count_units(text: str) -> int:
    return count_detail(text)["units"]


def strip_md(text: str) -> str:
    """Light Markdown cleanup used only for cue matching, never for display."""
    text = text.replace("\u00a0", " ").replace("`", "")
    text = re.sub(r"\*\*|__|~~|\*|_", "", text)
    return re.sub(r"\s+", " ", text).strip()


# ---------------------------------------------------------------- cue regexes

_FILLER_PARTS = [
    r"(?:hi|hello|hey)\b(?:\s+there)?\s*[!,.:;~—–-]+\s*",
    r"good\s+(?:morning|afternoon|evening)\b\s*[!,.:;~—–-]*\s*",
    r"(?:thanks|thank you)(?:\s+(?:so|very) much)?\s+for\s+(?:asking|the question|reaching out|your patience|your (?:question|message|time))\s*[!,.:;~—–-]*\s*",
    r"(?:that(?:'s|’s| is)|what(?:'s|’s| a)|this is a)\s+(?:a\s+)?(?:great|good|excellent|interesting|fair|fantastic|wonderful)\s+(?:question|point|idea|catch)\s*[!,.:;~—–-]*\s*",
    r"(?:great|good|excellent|interesting|fair|fantastic|wonderful)\s+(?:question|point|idea|catch)\s*[!,.:;~—–-]*\s*",
    r"(?:sure|certainly|of course|absolutely|no problem|no worries|happy to help|glad to help|i(?:'d|’d| would be| am|'m) (?:happy|glad) to help)\s*[!,.:;~—–-]+\s*",
    r"(?:okay|ok|alright|right|well|so)\s*[,!:;—–-]+\s*",
    r"(?:before we (?:dive in|get started|begin)|let(?:'s|’s| us) (?:dive in|get started|take a look))\s*[!,.:;~—–-]*\s*",
    r"(?:你好|您好|嗨|哈喽)(?:呀|啊|哦)?\s*[，,！!。.~～]+\s*",
    r"(?:好的|好呀|好啊|好嘞|当然|收到|明白|明白了|了解|了解啦)\s*[，,！!。.~～]+\s*",
    r"(?:这)?(?:是)?(?:一个)?(?:很好的?|非常好的?|不错的?|好|有意思的?)(?:问题|提问)\s*[！!。，,~～]*\s*",
    r"(?:感谢|谢谢)(?:你|您)?(?:的)?(?:提问|问题|咨询|反馈|耐心)\s*[！!。，,~～]*\s*",
    r"(?:很高兴|很乐意|乐意)(?:为你|为您|帮你|帮您)?(?:解答|回答|服务|效劳)?\s*[！!。，,~～]*\s*",
]
FILLER_RE = re.compile("(?:" + "|".join(f"(?:{p})" for p in _FILLER_PARTS) + ")", re.I)


def strip_fillers(text: str) -> tuple[str, str]:
    """Strip leading greeting/politeness tokens. Returns (matched, remainder)."""
    pos = 0
    matched = []
    while pos < len(text):
        m = FILLER_RE.match(text, pos)
        if not m or m.end() == pos:
            break
        matched.append(m.group(0).strip())
        pos = m.end()
    return " ".join(x for x in matched if x), text[pos:].strip()


PLAN_EN = re.compile(
    r"""^(?:
        (?:let\s+me|let(?:'s|’s)|i(?:'ll|’ll| will| am going to|(?:'m|’m) going to))
        (?:\s+(?:first|just|quickly|go ahead and))?
        \s+(?:take\s+a\s+look|have\s+a\s+look|look|check|inspect|examine|read|review|search|trace|run|test|start|begin|analy[sz]e|verify|investigate|see|think|explain|walk\s+(?:you\s+)?through|look\s+into|dig\s+into|figure\s+(?:this|it)\s+out|try)\b
      | (?:first|next|then|now|finally|to start|to begin|before (?:that|anything else))\s*,?\s+
        (?:let\s+me|let(?:'s|’s)|i(?:'ll|’ll| will| am going to|(?:'m|’m) going to)|we(?:'ll|’ll| will| are going to|(?:'re|’re) going to))\b
      | (?:we(?:'ll|’ll| will| are going to|(?:'re|’re) going to)|i(?:'ll|’ll| will| am going to|(?:'m|’m) going to))\s+(?:start|begin|first)\b
    )""",
    re.I | re.X,
)
PLAN_ZH = re.compile(
    r"^(?:那么?|那)?(?:让我|我|我们|下面我|接下来我|首先我)\s*(?:先|来|先去|先来)?\s*"
    r"(?:看看|看一下|查看(?:一下)?|检查(?:一下)?|查(?:一下|查)|分析(?:一下)?|梳理(?:一下)?|"
    r"了解(?:一下)?|阅读(?:一下)?|搜索(?:一下)?|排查(?:一下)?|定位(?:一下)?|确认(?:一下)?|"
    r"验证(?:一下)?|复现(?:一下)?|尝试(?:一下)?|思考(?:一下)?|研究(?:一下)?|运行(?:一下)?|"
    r"执行(?:一下)?|测试(?:一下)?|读(?:一下)?|跑(?:一下)?)"
)

PROCESS_EN = re.compile(
    r"^(?:(?:first|next|then|after that|afterwards|finally|also)\s*,?\s*)?"
    r"(?:(?:i|we)\s+(?:also\s+|first\s+|then\s+|just\s+|already\s+|have\s+|had\s+|quickly\s+)?"
    r"(?:checked|looked(?:\s+at|\s+into|\s+through)?|read|reviewed|ran|run|executed|tested|searched|"
    r"inspected|examined|traced|updated|edited|modified|changed|patched|tried|verified|confirmed|"
    r"completed|finished|removed|added|created|deleted|installed|cleaned|debugged|started|began|"
    r"restarted|configured|moved|renamed|copied|rebuilt|recompiled|formatted|linted|profiled|"
    r"benchmarked|merged|pushed|committed|deployed|re-?ran|walked through|went through|dug into|"
    r"investigated|reproduced|opened|located)\b"
    r"|(?:checked|looked at|reviewed|read|ran|executed|tested|searched|inspected|examined|traced|"
    r"updated|edited|modified|changed|patched|tried|verified|confirmed|completed|finished|removed|"
    r"added|created|deleted|installed|cleaned|debugged|reproduced|opened|located|started|began|"
    r"restarted|configured|moved|renamed|copied|rebuilt|recompiled|formatted|linted|profiled|"
    r"benchmarked|merged|pushed|committed|deployed|re-?ran)\b)",
    re.I,
)
PROCESS_ZH_VERBS = (
    r"检查了?|查看(?:了|过)|查了|分析了?|梳理了?|了解了?|阅读了?|读了?|搜索了?|排查了?|定位了?|"
    r"运行了?|跑了?|执行了?|测试了?|尝(?:试|过)了?|验证了?|确认了?|复现了?|修改了?|改了?|更新了?|"
    r"编辑了?|调整了?|删除了?|删了|移除了?|添加了?|加了|创建了?|写入了?|配置了?|安装了?|清理了?|"
    r"启动了?|重启了?|打开了?|看了|翻了|研究过|试过|跑过|查过|检查过"
)
PROCESS_ZH = re.compile(
    r"^(?:(?:然后|接着|随后|最后|首先|先|之后|另外|同时|又)\s*,?\s*)?"
    r"(?:(?:我|我们)\s*(?:先|又|也|已经|已|刚刚|刚|重新)?\s*(?:"
    + PROCESS_ZH_VERBS
    + r")"
    r"|(?:已|已经)\s*(?:检查|查看|分析|梳理|了解|阅读|读|搜索|排查|定位|运行|跑|执行|测试|验证|确认|"
    r"复现|尝试|修改|改|更新|编辑|调整|删除|移除|添加|创建|配置|安装|清理|启动|重启|打开)(?:了|过)?)"
)
_RESTATE_EN = (
    r"^(?:(?:you(?:'re|’re| are)\s+(?:asking|wondering)|you\s+(?:asked|want(?:ed)? to know|wanted to know)|"
    r"your question\s+(?:is|was|seems to be)|the question\s+(?:is|was)|to answer your question|"
    r"regarding your question|about your question)\b)"
)
_RESTATE_ZH = (
    r"^(?:(?:你|您)(?:刚才)?(?:想)?问的(?:是|就是)?|关于(?:你|您)(?:刚才)?(?:问|提到)的|"
    r"(?:你|您)的问题是|(?:你|您)想知道的是|(?:你|您)提到的是)"
)
RESTATE_RE = re.compile(_RESTATE_EN + "|" + _RESTATE_ZH, re.I)

STRONG_CUE = re.compile(
    r"(?:结论|答案|原因|根因|因为|所以|因此|因而|问题(?:在于|出在)|导致|发现|表明|说明|证明|"
    r"已修复|已解决|已通过|全部通过|测试通过|修复了|通过了?\b|"
    r"\b(?:conclusion|bottom line|the answer|the (?:root cause|bug|issue|problem|cause|reason) is|because|since|"
    r"therefore|thus|found|discovered|shows that|indicates that|means that|the fix is)\b)",
    re.I,
)
RESULT_CUE = re.compile(
    r"(?:结论|原因|根因|因为|所以|因此|因而|导致|造成|问题(?:在于|出在|是)|答案|结果|发现|表明|说明|"
    r"证明|意味着|可以|可行|不可以|不行|需要|只需|建议|应该|应当|修复|已修|已解决|解决|通过|失败|报错|"
    r"成功|生效|正常|改为|改成|改用|使用|采用|删除|删掉|移除|替换|换成|现在(?:已|能|可以|会)|"
    r"已经(?:修复|解决|通过|生效)|"
    + r"\b(?:because|therefore|thus|hence|so\b|found|root cause|cause|the issue is|"
    r"the problem is|the bug is|the answer|results?|passed|passes|passing|failed|fails|failing|error is|"
    r"succeeds|success|works|working|fixed|resolved|solution|recommend|should|could|can now|now returns|"
    r"now passes|to fix|conclusion|in short|bottom line|due to|which means|means that)\b)",
    re.I,
)


def classify_sentence(raw: str) -> tuple[str, str]:
    """Classify one sentence. Returns (kind, cleaned_text).

    kind is one of: filler, restatement, plan, process, substantive, empty.
    This is deliberately shallow: it only recognises surface cues.
    """
    text = strip_md(raw)
    if not text:
        return "empty", ""
    matched, rest = strip_fillers(text)
    if matched:
        if not rest or count_units(rest) == 0:
            return "filler", rest
        text = rest
    if RESTATE_RE.match(text) and not STRONG_CUE.search(text):
        return "restatement", text
    if PLAN_EN.match(text) or PLAN_ZH.match(text):
        if not STRONG_CUE.search(text):
            return "plan", text
    if (PROCESS_EN.match(text) or PROCESS_ZH.match(text)) and not RESULT_CUE.search(
        text
    ):
        return "process", text
    if count_units(text) == 0:
        return "empty", text
    return "substantive", text


# closers: generic sign-offs matched only when they make up the whole paragraph
_CLOSER_PARTS = [
    r"hope\s+(?:this|that|it)\s+helps",
    r"hope\s+(?:this|it)\s+(?:is|was)\s+helpful",
    r"let\s+me\s+know\s+if\s+(?:you\s+have|you(?:'ve|’ve|\s+have)?\s+got|there(?:'s|’s|\s+is)|you\s+need)\s+(?:any\s+)?(?:other\s+|more\s+|further\s+)?(?:questions?|anything(?:\s+else)?|help|clarification)",
    r"feel\s+free\s+to\s+(?:ask|reach\s+out|let\s+me\s+know|contact\s+me)",
    r"(?:happy|glad)\s+to\s+help",
    r"happy\s+coding",
    r"good\s+luck",
    r"all\s+the\s+best",
    r"cheers",
    r"希望(?:这|以上|这些|它)?(?:对你有帮助|对你有所帮助|能帮到你|对您有帮助|能帮到您|能(?:帮到|帮助)你)",
    r"如有(?:任何)?(?:问题|疑问|需要)",
    r"欢迎随时(?:联系|提问|交流|告诉我|追问)",
    r"有问题(?:可以)?随时(?:问|联系|告诉我)",
    r"祝你(?:顺利|好运|编码愉快|生活愉快|一切顺利)",
    r"祝你好运",
    r"编码愉快",
]
_CLOSER_ONE = re.compile(
    "(?:" + "|".join(f"(?:{p})" for p in _CLOSER_PARTS) + r")[\s,，;；!！。.~～…]*",
    re.I,
)


def is_generic_closer(text: str) -> bool:
    s = strip_md(text).strip()
    if not s:
        return False
    first = True
    while s:
        m = _CLOSER_ONE.match(s)
        if not m or m.end() == 0:
            return False
        first = False
        s = s[m.end() :].lstrip(" ,，;；!！。.~～…")
    return not first


NEXT_STEP_RE = re.compile(
    r"""(?:
      ^(?:(?:to\s+(?:fix|resolve|verify|confirm|check)\s+(?:this|it|the\s+(?:issue|bug|problem))|next|then|finally|now|after\s+that|afterwards|step\s*\d+)\s*[:：,\-]?\s*)?
        (?:please\s+)?(?:run|edit|open|replace|set|add|remove|delete|use|install|check|try|click|restart|fix|update|
        stop|start|create|choose|change|move|copy|rename|call|import|paste|apply|make|ensure|verify|test|read|
        review|commit|push|pull|revert|rollback|enable|disable|configure|define|write|send|ask|answer|provide|
        pass|include|keep|avoid|don['’]t|do\s+not|re-?run|execute|deploy|merge|back\s+up|reply|share|paste)\b
      | (?:you|we)\s+(?:can|should|need\s+to|may\s+want\s+to|might\s+want\s+to|will\s+need\s+to|must)\s+
        (?:run|edit|open|replace|set|add|remove|delete|use|install|check|try|click|restart|fix|update|start|stop|
        create|change|verify|test|read|review|commit|push|revert|disable|enable|configure|write|send|apply|paste|deploy|merge)\b
      | let\s+me\s+know\s+if\s+you(?:\s+want|(?:'d|’d| would)\s+like)\s+me\s+to\b
      | i\s+can\s+(?:also\s+)?(?:apply|make|run|fix|update|implement|open|push)\b
      | (?:下一步|接下来|然后|接着|最后|随后|现在)\s*[：:,，]?\s*
        (?:请|你可以|您可以|您可|建议|需要|只需|先|再|务必|记得)?\s*
        (?:把|打开|运行|修改|替换|执行|安装|检查|使用|设置|更新|删除|删掉|移除|创建|点击|重启|修复|改|调用|导入|
        确保|验证|测试|粘贴|提交|回滚|加上|添加|补上|重跑|重新运行|继续|尝试|查看|确认|配置|合并|推送|发布|回复|
        告诉我|发给我|备份|关闭|开启|贴出|复制|部署)
      | (?:请|你可以|您可以|建议你|建议您|需要你|你需要|务必|记得|先|试着|尝试|不妨)\s*
        (?:先|再|把|将)?\s*(?:打开|运行|修改|替换|执行|安装|检查|使用|设置|更新|删除|删掉|移除|创建|点击|重启|修复|改|
        调用|导入|确保|验证|测试|粘贴|提交|回滚|加上|添加|补上|重跑|重新运行|查看|查看一下|确认|配置|合并|推送|发布|
        备份|关闭|开启|把|删除第|删掉第|修改第|贴出|复制|部署|告诉我|发给我|回复)
      | 把.{1,60}(?:删掉|删除|改|改掉|修改|替换|换成|移到|加上|去掉|重命名)
      | 删掉|删除|修改|替换|运行|执行|安装|更新|重启|打开|把
    )""",
    re.I | re.X,
)
END_CONCLUSION_RE = re.compile(
    r"(?:结论|总之|综上|因此|所以|原因(?:是|在于)|根因|问题(?:在于|出在)|已修复|已解决|已通过|全部通过|"
    r"测试通过|现在(?:正常|可以|能|已经)|因为|导致|修复了|解决了|通过了?|"
    r"\b(?:the (?:fix|bug|issue|problem|cause|reason) is|in (?:short|summary|conclusion)|bottom line|therefore|"
    r"thus|fixed|resolved|passes|passed|all \d+ .*?pass|root cause|because|works now|now works|should work|"
    r"the answer is|which means|result is)\b)",
    re.I,
)


# ---------------------------------------------------------------- parsing


@dataclass
class Sentence:
    text: str
    offset: int
    line: int
    block_kind: str
    kind: str = ""


@dataclass
class Block:
    kind: str
    start_line: int
    end_line: int
    offset: int
    text: str = ""
    pieces: list[tuple[int, int, int, int]] = field(
        default_factory=list
    )  # joined_start, len, line_no, orig_offset
    items: list[dict[str, Any]] = field(default_factory=list)
    sentences: list[Sentence] = field(default_factory=list)
    content_lines: int = 0
    rows: int = 0
    info: str = ""
    closed: bool = True


FENCE_OPEN_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
HEADING_RE = re.compile(r"^ {0,3}#{1,6}(?:\s+(.*?))?\s*#*\s*$")
HR_RE = re.compile(r"^ {0,3}(?:(?:-\s*){3,}|(?:\*\s*){3,}|(?:_\s*){3,})$")
LIST_RE = re.compile(r"^(\s*)([-+*]|\d{1,9}[.)])\s+(.*)$")
TABLE_DELIM_RE = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(?:\|\s*:?-{2,}:?\s*)+\|?\s*$")
QUOTE_PREFIX_RE = re.compile(r"^(?: {0,3}> ?)+")


def _prose_piece(raw: str) -> tuple[str, int]:
    """Strip blockquote markers / outer whitespace; return (text, offset_in_raw)."""
    m = QUOTE_PREFIX_RE.match(raw)
    delta = m.end() if m else 0
    rest = raw[delta:]
    stripped = rest.strip()
    if not stripped:
        return "", delta
    delta += len(rest) - len(rest.lstrip())
    return stripped, delta


def _is_table_row(raw: str) -> bool:
    s = raw.strip()
    return len(s) >= 2 and s.startswith("|") and s.endswith("|")


def _table_start(lines: list[tuple[int, str]], i: int) -> bool:
    if i + 1 >= len(lines):
        return False
    if not _is_table_row(lines[i][1]):
        return False
    return bool(TABLE_DELIM_RE.match(lines[i + 1][1]))


def _block_start(lines: list[tuple[int, str]], i: int) -> bool:
    raw = lines[i][1]
    return bool(
        FENCE_OPEN_RE.match(raw)
        or HR_RE.match(raw)
        or HEADING_RE.match(raw)
        or LIST_RE.match(raw)
        or _table_start(lines, i)
    )


def parse_blocks(content: str) -> tuple[list[Block], list[int]]:
    """Parse normalized Markdown into structural blocks. Returns (blocks, line_starts)."""
    raw_lines = content.split("\n")
    starts: list[int] = []
    pos = 0
    for raw in raw_lines:
        starts.append(pos)
        pos += len(raw) + 1
    lines = [(idx + 1, raw) for idx, raw in enumerate(raw_lines)]
    line_start = {no: st for no, st in zip(range(1, len(raw_lines) + 1), starts)}
    blocks: list[Block] = []
    i = 0
    n = len(lines)

    while i < n:
        line_no, raw = lines[i]
        if not raw.strip():
            i += 1
            continue

        fm = FENCE_OPEN_RE.match(raw)
        if fm:
            marker = fm.group(1)
            fchar = marker[0]
            j = i + 1
            closed = False
            content_count = 0
            while j < n:
                cand = lines[j][1]
                cm = re.match(r"^ {0,3}(" + re.escape(fchar) + r"{3,})\s*$", cand)
                if cm and len(cm.group(1)) >= len(marker):
                    closed = True
                    break
                if cand.strip():
                    content_count += 1
                j += 1
            end_idx = j if closed else n - 1
            end_line_no, end_raw = lines[end_idx]
            b = Block(
                kind="code",
                start_line=line_no,
                end_line=end_line_no,
                offset=line_start[line_no],
                content_lines=content_count,
                info=fm.group(2).strip(),
                closed=closed,
            )
            blocks.append(b)
            i = end_idx + 1
            continue

        if HR_RE.match(raw):
            blocks.append(Block("hr", line_no, line_no, line_start[line_no]))
            i += 1
            continue

        hm = HEADING_RE.match(raw)
        if hm:
            blocks.append(
                Block(
                    "heading",
                    line_no,
                    line_no,
                    line_start[line_no],
                    text=(hm.group(1) or "").strip(),
                )
            )
            i += 1
            continue

        if _table_start(lines, i):
            j = i + 2
            while j < n and lines[j][1].strip() and "|" in lines[j][1]:
                j += 1
            end_line_no = lines[j - 1][0]
            rows = max(0, j - i - 2)
            blocks.append(
                Block("table", line_no, end_line_no, line_start[line_no], rows=rows)
            )
            i = j
            continue

        lm = LIST_RE.match(raw)
        if lm:
            start_line_no = line_no
            start_offset = line_start[line_no] + lm.start(3)
            items: list[dict[str, Any]] = []
            j = i
            while j < n:
                m = LIST_RE.match(lines[j][1])
                if m:
                    text = m.group(3).strip()
                    off = line_start[lines[j][0]] + m.start(3)
                    text = re.sub(r"^\[[ xX]\]\s+", "", text)
                    off += len(m.group(3)) - len(m.group(3).lstrip())
                    item = {
                        "line": lines[j][0],
                        "offset": off,
                        "text": text,
                        "ordered": bool(re.match(r"\d", m.group(2))),
                    }
                    k = j + 1
                    # indented continuation lines belong to the same item
                    while (
                        k < n
                        and lines[k][1].strip()
                        and not _block_start(lines, k)
                        and lines[k][1][:1] in (" ", "\t")
                    ):
                        cont = lines[k][1].strip()
                        if text:
                            text = text + " " + cont
                        else:
                            text = cont
                        k += 1
                    item["text"] = text
                    items.append(item)
                    j = k
                    continue
                if not lines[j][1].strip():
                    k = j
                    while k < n and not lines[k][1].strip():
                        k += 1
                    if k < n and LIST_RE.match(lines[k][1]):
                        j = k
                        continue
                break
            blocks.append(
                Block("list", start_line_no, lines[j - 1][0], start_offset, items=items)
            )
            i = j
            continue

        # paragraph
        pieces: list[dict[str, int]] = []
        parts: list[str] = []
        joined_len = 0
        j = i
        while j < n and lines[j][1].strip() and (j == i or not _block_start(lines, j)):
            text, delta = _prose_piece(lines[j][1])
            if text:
                if parts:
                    joined_len += 1  # joining space
                pieces.append(
                    {
                        "start": joined_len,
                        "length": len(text),
                        "line": lines[j][0],
                        "offset": line_start[lines[j][0]] + delta,
                    }
                )
                parts.append(text)
                joined_len += len(text)
            j += 1
        if parts:
            text_joined = " ".join(parts)
            b = Block(
                "paragraph",
                lines[i][0],
                lines[j - 1][0],
                pieces[0]["offset"],
                text=text_joined,
                pieces=[
                    (p["start"], p["length"], p["line"], p["offset"]) for p in pieces
                ],
            )
            blocks.append(b)
        i = j
    return blocks, starts


SENTENCE_BOUNDARY_RE = re.compile(r"(?:[。！？!?…]+[”’\"'）)\]】》」』]*|\.+(?=\s|$))")


def split_sentences(text: str) -> list[tuple[int, int, str]]:
    """Return [(start, end, sentence)] with offsets into text."""
    out: list[tuple[int, int, str]] = []
    start = 0
    for m in SENTENCE_BOUNDARY_RE.finditer(text):
        end = m.end()
        seg = text[start:end]
        if seg.strip():
            lead = len(seg) - len(seg.lstrip())
            out.append((start + lead, end, seg.strip()))
        start = end
    tail = text[start:]
    if tail.strip():
        lead = len(tail) - len(tail.lstrip())
        out.append((start + lead, len(text), tail.strip()))
    return out


def _locate_in_paragraph(block: Block, idx: int) -> tuple[int, int]:
    for pstart, plen, line_no, orig in block.pieces:
        if pstart <= idx <= pstart + plen:
            return line_no, orig + (idx - pstart)
    if block.pieces:
        pstart, plen, line_no, orig = block.pieces[-1]
        return line_no, orig + plen
    return block.start_line, block.offset


def build_sentences(blocks: list[Block]) -> None:
    for b in blocks:
        if b.kind == "paragraph":
            for s, e, txt in split_sentences(b.text):
                line_no, off = _locate_in_paragraph(b, s)
                b.sentences.append(Sentence(txt, off, line_no, "paragraph"))
        elif b.kind == "list":
            for item in b.items:
                for s, e, txt in split_sentences(item["text"]):
                    b.sentences.append(
                        Sentence(txt, item["offset"] + s, item["line"], "list")
                    )
        # code / table / heading sentences are deliberately ignored


# ---------------------------------------------------------------- analysis


class _Ctx:
    def __init__(self, lines: list[int]):
        self.starts = lines

    def loc(self, offset: int) -> tuple[int, int]:
        idx = bisect.bisect_right(self.starts, offset) - 1
        if idx < 0:
            idx = 0
        return idx + 1, offset - self.starts[idx] + 1


def _snippet(text: str, limit: int = 72) -> str:
    text = re.sub(r"\s+", " ", text).strip()
    return text if len(text) <= limit else text[: limit - 1] + "…"


def analyze(
    content: str,
    *,
    max_lead_words: int = DEFAULT_MAX_LEAD_WORDS,
    max_paragraph_words: int = DEFAULT_MAX_PARAGRAPH_WORDS,
    max_sentence_words: int = DEFAULT_MAX_SENTENCE_WORDS,
    max_total_words: int = DEFAULT_MAX_TOTAL_WORDS,
    max_code_lines: int = DEFAULT_MAX_CODE_LINES,
) -> dict[str, Any]:
    if content.startswith("\ufeff"):
        content = content[1:]
    content = content.replace("\r\n", "\n").replace("\r", "\n")
    blocks, starts = parse_blocks(content)
    build_sentences(blocks)
    ctx = _Ctx(starts)
    findings: list[dict[str, Any]] = []

    def add(
        rule: str, severity: str, offset: int, message: str, evidence: str = ""
    ) -> None:
        line, col = ctx.loc(offset)
        findings.append(
            {
                "rule": rule,
                "severity": severity,
                "weight": WEIGHTS.get(rule, 0) if severity == "warn" else 0,
                "line": line,
                "column": col,
                "offset": offset,
                "message": message,
                "evidence": _snippet(evidence),
            }
        )

    # classify all sentences (paragraphs and list items)
    for b in blocks:
        for s in b.sentences:
            s.kind, _ = classify_sentence(s.text)

    paragraphs = [b for b in blocks if b.kind == "paragraph"]
    lists = [b for b in blocks if b.kind == "list"]
    codes = [b for b in blocks if b.kind == "code"]
    tables = [b for b in blocks if b.kind == "table"]
    headings = [b for b in blocks if b.kind == "heading"]

    para_units = [sum(count_units(s.text) for s in b.sentences) for b in paragraphs]
    list_units = [count_units(it["text"]) for lb in lists for it in lb.items]
    total_units = sum(para_units) + sum(list_units)
    prose_sentences = [
        s for b in blocks if b.kind in ("paragraph", "list") for s in b.sentences
    ]

    # ---------- structural positions
    first_structural = None
    before_struct = 0
    for b in blocks:
        if b.kind in ("heading", "list", "code", "table"):
            first_structural = {
                "kind": b.kind,
                "line": b.start_line,
                "prose_units_before": before_struct,
            }
            break
        if b.kind == "paragraph":
            before_struct += sum(count_units(s.text) for s in b.sentences)
    if first_structural is None:
        first_structural = {
            "kind": None,
            "line": None,
            "prose_units_before": before_struct,
        }

    lead_block: Block | None = None
    for b in blocks:
        if b.kind in ("heading", "hr"):
            continue
        if b.kind == "paragraph":
            lead_block = b
        break

    longest_para = None
    longest_para_units = 0
    for b, u in zip(paragraphs, para_units):
        if u > longest_para_units:
            longest_para_units = u
            longest_para = {
                "line": b.start_line,
                "units": u,
                "sentences": len(b.sentences),
            }
    longest_sent = None
    longest_sent_units = 0
    for s in prose_sentences:
        u = count_units(s.text)
        if u > longest_sent_units:
            longest_sent_units = u
            longest_sent = {"line": s.line, "units": u, "text": _snippet(s.text, 48)}

    lead_metrics: dict[str, Any] | None = None
    if lead_block is not None:
        det = count_detail(lead_block.text)
        lead_metrics = {
            "line": lead_block.start_line,
            "offset": lead_block.offset,
            "units": det["units"],
            "english_words": det["english_words"],
            "cjk_chars": det["cjk_chars"],
            "sentences": len(lead_block.sentences),
            "first_substantive_units_before": None,
        }
        acc = 0
        for s in lead_block.sentences:
            if s.kind == "substantive":
                lead_metrics["first_substantive_units_before"] = acc
                break
            acc += count_units(s.text)

    metrics: dict[str, Any] = {
        "total_units": total_units,
        "paragraph_units": sum(para_units),
        "list_units": sum(list_units),
        "paragraphs": len(paragraphs),
        "list_items": len(list_units),
        "list_blocks": len(lists),
        "headings": len(headings),
        "code_blocks": len(codes),
        "code_lines": sum(c.content_lines for c in codes),
        "table_blocks": len(tables),
        "table_rows": sum(t.rows for t in tables),
        "sentences": len(prose_sentences),
        "first_structural_block": first_structural,
        "lead": lead_metrics,
        "longest_paragraph": longest_para,
        "longest_sentence": longest_sent,
        "ending": {
            "kind": None,
            "line": None,
            "next_step": False,
            "conclusion_cue": False,
            "generic_closer": False,
        },
    }
    thresholds = {
        "max_lead_words": max_lead_words,
        "max_paragraph_words": max_paragraph_words,
        "max_sentence_words": max_sentence_words,
        "max_total_words": max_total_words,
        "max_code_lines": max_code_lines,
    }

    def result() -> dict[str, Any]:
        warn_penalty = sum(f["weight"] for f in findings if f["severity"] == "warn")
        score = round(max(0.0, 100.0 - warn_penalty), 1)
        grade = grade_for(score)
        passed = not any(f["severity"] == "warn" for f in findings)
        findings_sorted = sorted(
            findings, key=lambda f: (f["line"], f["column"], f["rule"])
        )
        return {
            "tool": "answerfirst",
            "version": __version__,
            "score": score,
            "grade": grade,
            "grade_label": GRADE_LABELS[grade],
            "verdict": "pass" if passed else "revise",
            "passed": passed,
            "thresholds": thresholds,
            "metrics": metrics,
            "findings": findings_sorted,
        }

    # ---------- empty / structured-only / short replies
    for c in codes:
        if not c.closed:
            add(
                "unclosed_code_fence",
                "info",
                c.offset,
                "代码围栏没有闭合；其后内容全部按代码处理，请检查 Markdown。",
                "",
            )
    if total_units == 0:
        if codes:
            add(
                "code_only_reply",
                "info",
                codes[0].offset,
                "回复只有代码块（或代码块后没有可读正文）；不惩罚代码本身，按通过处理。",
                "",
            )
        elif tables:
            add(
                "structured_only_reply",
                "info",
                tables[0].offset,
                "回复只有表格；表格不参与正文长度，按通过处理。",
                "",
            )
        elif headings:
            add(
                "structured_only_reply",
                "info",
                headings[0].offset,
                "回复只有标题；按通过处理。",
                "",
            )
        else:
            add(
                "no_measurable_content",
                "info",
                0,
                "没有可测量的正文、列表、代码或表格。",
                "",
            )
        return result()

    substantive = [s for s in prose_sentences if s.kind == "substantive"]
    non_empty = [s for s in prose_sentences if s.kind != "empty"]

    # short single-sentence replies are treated as direct answers
    if total_units <= SHORT_REPLY_UNITS and len(non_empty) <= 1:
        first_off = non_empty[0].offset if non_empty else 0
        add(
            "short_reply",
            "info",
            first_off,
            f"短回复（{total_units} 单位，单句）按直接回答处理，不检查首段结构。",
            non_empty[0].text if non_empty else "",
        )
        _ending_metrics(metrics, blocks, total_units, add)
        return result()

    # ---------- ending observations (before early returns for warnings)
    ending = _ending_metrics(metrics, blocks, total_units, add)

    # ---------- lead / opening / process-only
    if not substantive:
        kinds = [s.kind for s in non_empty]
        has_process = any(k in ("process", "plan") for k in kinds)
        first_off = non_empty[0].offset if non_empty else 0
        msg = (
            "通篇只有过程/计划陈述，没有给出结论、结果或下一步。"
            if has_process
            else "通篇只有寒暄或复述，没有给出实质结论。"
        )
        add(
            "no_conclusion",
            "warn",
            first_off,
            msg,
            non_empty[0].text if non_empty else "",
        )
    else:
        first_sub_off = substantive[0].offset
        if lead_block is not None:
            lead_has_sub = any(s.kind == "substantive" for s in lead_block.sentences)
            # filler / restatement / plan before the first substantive sentence
            # (inspect the first substantive sentence too: it may carry a filler prefix)
            seq = lead_block.sentences
            filler_seen = False
            restate_seen = False
            plan_seen = False
            process_seen = False
            restate_s: Sentence | None = None
            plan_s: Sentence | None = None
            for s in seq:
                fm, rem = strip_fillers(strip_md(s.text))
                if fm:
                    filler_seen = True
                if s.kind == "substantive":
                    break
                if s.kind == "filler":
                    continue
                if s.kind == "restatement":
                    restate_seen = True
                    restate_s = restate_s or s
                elif s.kind == "plan":
                    plan_seen = True
                    plan_s = plan_s or s
                elif s.kind == "process":
                    process_seen = True
                    plan_s = plan_s or s
            if lead_has_sub:
                if filler_seen:
                    add(
                        "filler_opening",
                        "warn",
                        seq[0].offset,
                        "开头有寒暄/客套，结论被推后；直接给结论或下一步。",
                        seq[0].text,
                    )
                if restate_seen:
                    add(
                        "restates_question",
                        "warn",
                        seq[0].offset,
                        "开头在复述问题而不是给结论；把回答提前。",
                        seq[0].text,
                    )
                if plan_seen:
                    add(
                        "plan_before_conclusion",
                        "warn",
                        seq[0].offset,
                        "开头先宣布计划/过程，结论排在其后；先给结论。",
                        seq[0].text,
                    )
            else:
                # lead has no substantive sentence; first substantive is later in the reply
                if filler_seen:
                    add(
                        "filler_opening",
                        "warn",
                        lead_block.offset,
                        "首段只有寒暄/客套，实质结论出现在后文；直接给结论或下一步。",
                        lead_block.text,
                    )
                if restate_seen:
                    off = restate_s.offset if restate_s is not None else seq[0].offset
                    add(
                        "restates_question",
                        "warn",
                        off,
                        "首段只在复述问题，结论出现在后文；先给结论。",
                        restate_s.text if restate_s is not None else lead_block.text,
                    )
                if plan_seen or process_seen:
                    off = plan_s.offset if plan_s is not None else seq[0].offset
                    add(
                        "plan_before_conclusion",
                        "warn",
                        off,
                        "首段只是计划或过程叙述，结论出现在后文；先给结论。",
                        plan_s.text if plan_s is not None else lead_block.text,
                    )
        # filler deeper in the paragraph before any substantive? handled via sentence kinds above
        if lead_metrics is not None:
            if lead_metrics["units"] > max_lead_words:
                add(
                    "lead_long",
                    "warn",
                    lead_block.offset if lead_block is not None else 0,
                    f"首段 {lead_metrics['units']} 单位 > 阈值 {max_lead_words}；核心结论应在首段一眼可见。",
                    lead_block.text if lead_block is not None else "",
                )

    # ---------- long paragraphs (lead handled by lead_long), long sentences, total
    if lead_block is not None:
        for b, u in zip(paragraphs, para_units):
            if b is lead_block:
                continue
            if u > max_paragraph_words:
                add(
                    "paragraph_long",
                    "warn",
                    b.offset,
                    f"段落 {u} 单位 > 阈值 {max_paragraph_words}；拆短或改成列表。",
                    b.text,
                )
    for s in prose_sentences:
        if s.block_kind == "paragraph" and count_units(s.text) > max_sentence_words:
            add(
                "sentence_long",
                "warn",
                s.offset,
                f"句子 {count_units(s.text)} 单位 > 阈值 {max_sentence_words}；拆成短句。",
                s.text,
            )
    if total_units > max_total_words:
        add(
            "total_long",
            "warn",
            0,
            f"总阅读量 {total_units} 单位（正文+列表，代码/表格不计）> 阈值 {max_total_words}；考虑压缩或分层。",
            "",
        )

    # ---------- leading long code before any substantive prose
    first_sub_index = None
    for idx, b in enumerate(blocks):
        if b.kind == "paragraph" and any(s.kind == "substantive" for s in b.sentences):
            first_sub_index = idx
            break
    if first_sub_index is not None and substantive:
        warned_code = False
        for idx, b in enumerate(blocks[:first_sub_index]):
            if b.kind != "code":
                continue
            if b.content_lines >= max_code_lines:
                if not warned_code:
                    add(
                        "code_before_conclusion",
                        "warn",
                        b.offset,
                        f"在给出任何实质结论前先贴了 {b.content_lines} 行代码（阈值 {max_code_lines}）；先给结论或说明，再贴代码。",
                        f"代码块 {b.start_line}-{b.end_line} 行",
                    )
                    warned_code = True
            elif not warned_code:
                add(
                    "short_code_first",
                    "info",
                    b.offset,
                    f"开头代码块 {b.content_lines} 行，未超过 {max_code_lines} 行阈值，不计为埋没。",
                    "",
                )

    # ---------- ending metrics already computed; no extra mutation
    _ = ending
    return result()


def _ending_metrics(
    metrics: dict[str, Any], blocks: list[Block], total_units: int, add
) -> dict[str, Any]:
    """Fill metrics['ending']; emit info/warn about ending where warranted."""
    ending = metrics["ending"]
    meaningful = [b for b in blocks if b.kind in ("paragraph", "list", "code", "table")]
    if not meaningful:
        return ending
    last = meaningful[-1]
    paras = [b for b in blocks if b.kind == "paragraph"]
    last_para = paras[-1] if paras else None

    def para_has_next(b: Block | None) -> bool:
        return bool(
            b and any(NEXT_STEP_RE.match(strip_md(s.text)) for s in b.sentences)
        )

    def para_has_conclusion(b: Block | None) -> bool:
        return bool(b and END_CONCLUSION_RE.search(strip_md(b.text)))

    def list_has_next(b: Block) -> bool:
        items = b.items[-2:] if len(b.items) >= 2 else b.items
        return any(NEXT_STEP_RE.match(strip_md(it["text"])) for it in items)

    if last.kind == "paragraph" and is_generic_closer(last.text):
        ending["kind"] = "closer"
        ending["line"] = last.start_line
        ending["generic_closer"] = True
        prev = paras[-2] if len(paras) >= 2 else None
        prev_next = para_has_next(prev)
        prev_concl = para_has_conclusion(prev)
        ending["next_step"] = prev_next
        ending["conclusion_cue"] = prev_concl
        if prev_next or prev_concl:
            add(
                "closing_pleasantry",
                "info",
                last.offset,
                "结尾有泛泛客套，但前文已有下一步或结论，仅作提示。",
                last.text,
            )
        elif total_units >= 60:
            add(
                "vague_ending",
                "warn",
                last.offset,
                "结尾只有泛泛客套，没有具体下一步或结论；换成具体行动或落点。",
                last.text,
            )
        else:
            add(
                "generic_closer",
                "info",
                last.offset,
                "以泛泛客套结尾；短回复可接受。",
                last.text,
            )
        return ending

    if last.kind == "list":
        ending["kind"] = "list"
        ending["line"] = last.start_line
        ending["next_step"] = list_has_next(last)
        if not ending["next_step"]:
            ending["conclusion_cue"] = bool(
                END_CONCLUSION_RE.search(strip_md(last.text))
            )
        return ending

    anchor = (
        last_para
        if last.kind in ("code", "table")
        else (last if last.kind == "paragraph" else None)
    )
    if anchor is None:
        return ending
    ending["kind"] = last.kind if last.kind in ("code", "table") else "paragraph"
    ending["line"] = anchor.start_line
    ending["next_step"] = para_has_next(anchor)
    ending["conclusion_cue"] = para_has_conclusion(anchor)
    if ending["next_step"]:
        return ending
    if ending["conclusion_cue"]:
        add(
            "no_explicit_next_step",
            "info",
            anchor.offset,
            "结尾以结论收束，未见明确行动指令；陈述型回答可接受。",
            "",
        )
        return ending
    if total_units >= 120:
        add(
            "missing_next_step",
            "warn",
            anchor.offset,
            "长回复结尾既没有明确下一步，也没有落点结论；用具体行动或结论收束。",
            anchor.text,
        )
    else:
        add(
            "no_explicit_next_step",
            "info",
            anchor.offset,
            "结尾未见明确下一步或结论线索；回复不长，仅作提示。",
            "",
        )
    return ending


# ---------------------------------------------------------------- reporting


def format_report(result: dict[str, Any]) -> str:
    m = result["metrics"]
    t = result["thresholds"]
    verdict = "通过" if result["passed"] else "需改写"
    grade = result["grade"]
    lines = [
        f"answerfirst {result['version']} · 结论前置结构体检（启发式，只查结构，不判事实对错）",
        f"结论: {verdict} | 得分 {result['score']:g}/100 | 等级 {grade}（{result['grade_label']}）",
    ]
    lead = m.get("lead")
    if lead:
        lead_txt = (
            f"首段 行{lead['line']}：{lead['units']} 单位（中文 {lead['cjk_chars']} 字 / 英文 {lead['english_words']} 词），"
            f"阈值 {t['max_lead_words']}"
        )
    else:
        lead_txt = "首段：无正文首段（以标题/列表/代码/表格开头）"
    lines.append(
        f"阅读量: {m['total_units']} 单位（段落 {m['paragraph_units']} / 列表 {m['list_units']}；"
        f"代码 {m['code_lines']} 行、表格 {m['table_rows']} 行不计） | 总阈值 {t['max_total_words']}"
    )
    lines.append(f"首段: {lead_txt}")
    fs = m["first_structural_block"]
    if fs["kind"]:
        lines.append(
            f"首个结构块: {fs['kind']} 行{fs['line']}，之前正文 {fs['prose_units_before']} 单位"
        )
    else:
        lines.append(
            f"首个结构块: 无（标题/列表/代码/表格均未出现），正文 {fs['prose_units_before']} 单位"
        )
    lp = m.get("longest_paragraph")
    ls = m.get("longest_sentence")
    lines.append(
        "最长段落: "
        + (
            f"行{lp['line']} {lp['units']} 单位/{lp['sentences']} 句（阈值 {t['max_paragraph_words']}）"
            if lp
            else "无"
        )
        + " | 最长句: "
        + (
            f"行{ls['line']} {ls['units']} 单位（阈值 {t['max_sentence_words']}）"
            if ls
            else "无"
        )
    )
    e = m["ending"]
    lines.append(
        "结尾: "
        + (f"行{e['line']} 类型 {e['kind']}；" if e["line"] else "无；")
        + f"明确下一步={'是' if e['next_step'] else '否'}，结论线索={'是' if e['conclusion_cue'] else '否'}，泛泛客套={'是' if e['generic_closer'] else '否'}"
    )
    warns = [f for f in result["findings"] if f["severity"] == "warn"]
    infos = [f for f in result["findings"] if f["severity"] == "info"]
    lines.append("")
    if not result["findings"]:
        lines.append("没有发现规则命中。启发式检查通过不等于内容正确。")
    else:
        lines.append(f"发现（{len(warns)} warn / {len(infos)} info，按位置排序）：")
        for f in result["findings"]:
            ev = f" — “{f['evidence']}”" if f["evidence"] else ""
            lines.append(
                f"  [{f['severity'].upper()}] 行 {f['line']}:{f['column']}（字符 {f['offset']}，0 起） {f['rule']}: {f['message']}{ev}"
            )
        if warns:
            lines.append("")
            lines.append(
                "优先处理 WARN：把结论或下一步提前、拆开过长段落/句子；改写后重跑。"
            )
    lines.append("提示：只看结构线索，不判断事实正确性；不确定时以人工判断为准。")
    return "\n".join(lines)


# ---------------------------------------------------------------- CLI


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="answerfirst",
        description="检查一段 Agent 回复是否把结论/下一步埋在寒暄、计划、过程流水、长段落或大段代码后面（离线启发式，只读，不改写）。",
    )
    p.add_argument(
        "path",
        nargs="?",
        default="-",
        help="Markdown/纯文本文件路径；'-' 或省略从 stdin 读取（UTF-8）",
    )
    p.add_argument(
        "--json",
        action="store_true",
        help="输出机读 JSON（含 score/grade/findings/metrics）",
    )
    p.add_argument(
        "--max-lead-words",
        type=int,
        default=DEFAULT_MAX_LEAD_WORDS,
        metavar="N",
        help=f"首段允许的最大单位数（默认 {DEFAULT_MAX_LEAD_WORDS}；1 个英文词或 1 个汉字 = 1 单位）",
    )
    p.add_argument(
        "--max-paragraph-words",
        type=int,
        default=DEFAULT_MAX_PARAGRAPH_WORDS,
        metavar="N",
        help=f"非首段正文段落上限（默认 {DEFAULT_MAX_PARAGRAPH_WORDS}）",
    )
    p.add_argument(
        "--max-sentence-words",
        type=int,
        default=DEFAULT_MAX_SENTENCE_WORDS,
        metavar="N",
        help=f"正文单句上限（默认 {DEFAULT_MAX_SENTENCE_WORDS}）",
    )
    p.add_argument(
        "--max-total-words",
        type=int,
        default=DEFAULT_MAX_TOTAL_WORDS,
        metavar="N",
        help=f"总阅读量上限，含段落与列表，不含代码/表格（默认 {DEFAULT_MAX_TOTAL_WORDS}）",
    )
    p.add_argument(
        "--max-code-lines",
        type=int,
        default=DEFAULT_MAX_CODE_LINES,
        metavar="N",
        help=f"结论前代码块允许的最大内容行数（默认 {DEFAULT_MAX_CODE_LINES}）",
    )
    p.add_argument("--version", action="version", version=f"answerfirst {__version__}")
    return p


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    parser = build_parser()
    args = parser.parse_args(argv)
    problems = []
    if args.max_lead_words <= 0:
        problems.append("--max-lead-words 必须为正整数")
    if args.max_paragraph_words <= 0:
        problems.append("--max-paragraph-words 必须为正整数")
    if args.max_sentence_words <= 0:
        problems.append("--max-sentence-words 必须为正整数")
    if args.max_total_words <= 0:
        problems.append("--max-total-words 必须为正整数")
    if args.max_code_lines <= 0:
        problems.append("--max-code-lines 必须为正整数")
    if problems:
        print("answerfirst: " + "；".join(problems), file=sys.stderr)
        return 2

    try:
        if args.path == "-":
            buf = getattr(sys.stdin, "buffer", None)
            if buf is not None:
                data = buf.read()
            else:
                data = sys.stdin.read().encode("utf-8")
        else:
            with open(args.path, "rb") as fh:
                data = fh.read()
        content = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        print(f"answerfirst: 输入不是有效的 UTF-8 文本: {exc}", file=sys.stderr)
        return 2
    except OSError as exc:
        print(f"answerfirst: 读不了输入: {exc}", file=sys.stderr)
        return 2

    if not content.strip():
        print("answerfirst: 输入为空（只有空白字符）", file=sys.stderr)
        return 2

    result = analyze(
        content,
        max_lead_words=args.max_lead_words,
        max_paragraph_words=args.max_paragraph_words,
        max_sentence_words=args.max_sentence_words,
        max_total_words=args.max_total_words,
        max_code_lines=args.max_code_lines,
    )
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(format_report(result))
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
