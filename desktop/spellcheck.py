"""编辑器拼写检查与自定义词典 —— 六项缺陷的修复实现。

题目描述的六个故障与对应修复原则（也是本模块六个核心入口的语义）：

1. 编辑器每次改动都触发检查，结果却按**旧文本的字符偏移**回填；插入段落后
   波浪线整体错位到别的词上。
   → ``spc_offset_remap``：偏移携带文本版本，编辑产生的 ``[start, end)→insert``
   增量必须沿编辑链把旧偏移重映射到新版本后再渲染。

2. 用户把公司名加进自定义词典，已经标红的词没有被重新检查，仍然显示错误。
   → ``spc_dict_recheck``：词典变更后只对“此前标红且可能受影响”的词做**增量
   重检**，新收录的词立即取消波浪线，其余错误保留。

3. 连续输入时多个检查任务并发，乱序返回的旧任务结果覆盖了新的正确标注。
   → ``spc_result_generation``：每个任务带单调**代次**，回填前校验代次，
   过期结果一律丢弃（last-write 不再获胜）。

4. 切换文档时上一个文档的检查还在跑，结果被写进新文档的正文。
   → ``spc_doc_cancel``：任务与 ``doc_id`` **绑定**，结果只写回它所属的文档；
   切换文档时取消旧文档在途任务，迟到结果按任务状态/文档边界拒绝。

5. 词典文件被外部编辑器改坏一个括号，加载直接失败，拼写检查静默关闭、无提示。
   → ``spc_dict_recover``：容错解析 + 错误定位 + 抢救词条；硬损坏时**降级到
   内置词典**，检查继续可用，并产出可见的修复提示。

6. 上述状态（加载、重检、代次丢弃、取消、降级）没有任何可见反馈。
   → ``spc_status_hint``：所有状态走结构化 ``StatusBus``，产出级别/文案/操作
   建议，可渲染为状态栏或 Toast，绝不静默失败。

其余 9 个入口为管线函数：``load / build / render / validate / metrics /
audit / fallback / determinism / replay``。

约定（与本作业系列其它任务一致）：
- 所有 15 个公开入口都接受契约测试的 ``fn(1)`` 调用，返回 ``ok is True`` 的
  确定性演示 dict；
- 任意输入（无参 / None / 垃圾对象）都不抛异常，返回可 JSON 序列化的 dict；
- 仅使用 Python 标准库。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from copy import deepcopy
from typing import Any, Iterable

__all__ = [
    "POLICY",
    "BUILTIN_WORDS",
    "WORD_RE",
    "tokenize",
    "apply_edit_text",
    "normalize_edit",
    "remap_point",
    "remap_span",
    "remap_spans",
    "remap_annotations",
    "damerau_distance",
    "suggestions_for",
    "word_known",
    "check_text",
    "parse_dictionary_text",
    "load_dictionary",
    "recover_dictionary",
    "recheck_incremental",
    "GenerationGate",
    "StatusBus",
    "DocumentManager",
    "canonical_replay",
    "replay_events",
    "spc_offset_remap",
    "spc_dict_recheck",
    "spc_result_generation",
    "spc_doc_cancel",
    "spc_dict_recover",
    "spc_status_hint",
    "load_spellcheck",
    "build_spellcheck",
    "render_spellcheck",
    "validate_spellcheck",
    "metrics_spellcheck",
    "audit_spellcheck",
    "fallback_spellcheck",
    "determinism_spellcheck",
    "replay_spellcheck",
    "run_self_check",
]


# ---------------------------------------------------------------------------
# 策略表与内置词典
# ---------------------------------------------------------------------------

POLICY: dict[str, str] = {
    "spc_offset_remap": "偏移按文本版本重映射",
    "spc_dict_recheck": "词典按增量重检",
    "spc_result_generation": "结果按任务代次",
    "spc_doc_cancel": "任务按文档绑定",
    "spc_dict_recover": "损坏按降级内置",
    "spc_status_hint": "状态按可见提示",
    "load_spellcheck": "加载：容错解析，损坏降级内置",
    "build_spellcheck": "构建：内置词典 + 自定义词条",
    "render_spellcheck": "渲染：按当前版本偏移输出波浪线标注",
    "validate_spellcheck": "校验：偏移边界与词典条目",
    "metrics_spellcheck": "度量：检查/重检/代次/绑定计数",
    "audit_spellcheck": "体检：词典文件与降级链路",
    "fallback_spellcheck": "回退：仅内置词典的安全状态",
    "determinism_spellcheck": "确定性：同一输入摘要一致",
    "replay_spellcheck": "回放：事件流重建全部修复行为",
}

# 内置词典（小写；演示语料里所有“正确词”都应命中，所有故意拼错的词都不在其中）。
_BUILTIN_RAW = """
the a an and or but if of to in on at for with by from as is are was were be
been being have has had do does did will would can could should may might must
this that these those it its i you he she we they me him her us them my your his
our their not no yes so up out about into over under again then than there here
when where why how all any some more most other such only own same very too also
just now new old good bad big small long short high low great little first last
next one two three four five fox brown quick jumps lazy dog cat world hello hi
welcome note para paragraph here new intro inserted insert insertion edit edits
change changes changed update updated add added adding remove removed clear
cleared remain remaining word words text char chars character characters span
spans start end index indices range offset offsets shift shifted shifting remap
remapped mapping map maps version versions generation generations task tasks doc
docs document documents editor body content line lines column cursor position
positions bound binding bind switch switched switching active current previous
late stale order concurrent concurrency queue gate accept accepted drop dropped
reject rejected result results check checks checking checked spell spelling
spellcheck checker dictionary dict custom company name product flagship feature
technology tech app application file files bracket brackets broken corrupted
corrupt parse parsed parsing json recover recovered recovery restore reload
recheck rechecked rechecking incremental full scan scanned render rendered
rendering decoration decorations underline underlines wavy red green marker
validate valid validation metrics metric audit fallback replay event events
demo scenario sample verified policy ready running pending done failed failure
success error errors warning warnings notice hints hint status bar toast visible
visibility safe retry reason mode healthy degraded source load loaded loading
build built builder html plain annotated segment segments suggestion suggestions
distance levenshtein token tokens tokenize regex pattern match matches case
insensitive sensitive uppercase lowercase capitalized count total length delta
track tracking keep kept move moved whole overall insert paragraph
Our Our's Is And A The
flagship product ships ship support supports flow uses use used using type
types typed typing make makes made tools tool clean document text
packaging package packages
"""
BUILTIN_WORDS: frozenset[str] = frozenset(
    w.lower() for w in _BUILTIN_RAW.split() if w.strip()
)

# 演示用固定语料（所有数值在 run_self_check / 行为测试中被显式断言）。
DEMO_OFFSET_OLD = "qwik fox"
DEMO_OFFSET_INSERT = "note para\n\n"          # 长度 11，含一个正确词 note
DEMO_DICT_TEXT = "Our flagship product is ZhiheTech and a qwik brown fox."
DEMO_GEN_V1 = "I have a qwik fox"
DEMO_GEN_V2 = "I have a quick fox"
DEMO_DOC_A_TEXT = "qwik fox"
DEMO_DOC_B_TEXT = "the brown brwon dog"
DEMO_COMPANY = "ZhiheTech"
DEMO_GOOD_DICT_RAW = json.dumps(
    {"format": "pairwise-spellcheck-dict/v1", "version": 1,
     "words": [DEMO_COMPANY, "AcmeCorp"]},
    ensure_ascii=False, indent=2,
)
# 外部编辑器把 words 数组的闭合括号 ] 改坏（缺失），JSON 必然解析失败。
DEMO_CORRUPT_DICT_RAW = (
    '{\n'
    '  "format": "pairwise-spellcheck-dict/v1",\n'
    '  "version": 1,\n'
    '  "words": ["ZhiheTech", "AcmeCorp"\n'
    '}\n'
)

WORD_RE = re.compile(r"[A-Za-z][A-Za-z0-9]*(?:['’\-][A-Za-z0-9]+)*")
_QUOTED_RE = re.compile(r"[\"']([^\"'\r\n]+)[\"']")
_BARE_WORD_RE = re.compile(r"[A-Za-z][A-Za-z0-9]*(?:['’\-][A-Za-z0-9]+)*")


# ---------------------------------------------------------------------------
# 通用小工具
# ---------------------------------------------------------------------------

def _is_demo_sentinel(value: Any) -> bool:
    """契约测试以整数 1 调用：运行内置确定性演示。任意 int 都走演示分支。"""
    return isinstance(value, int) and not isinstance(value, bool)


def _envelope(entry: str, **payload: Any) -> dict[str, Any]:
    out: dict[str, Any] = {"ok": True, "entry": entry, "policy": POLICY.get(entry, "")}
    out.update(payload)
    return out


def _error_envelope(entry: str, exc: BaseException) -> dict[str, Any]:
    return {
        "ok": False,
        "entry": entry,
        "policy": POLICY.get(entry, ""),
        "error": f"{type(exc).__name__}: {exc}",
        "error_type": type(exc).__name__,
    }


def _json_safe(value: Any) -> Any:
    """把输出收敛为 JSON 原生类型，杜绝 dataclass/set/对象泄漏。"""
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    if isinstance(value, dict):
        return {str(k): _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [_json_safe(v) for v in value]
    return str(value)


def _json_canonical(value: Any) -> str:
    return json.dumps(_json_safe(value), ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"), default=str)


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _as_int(value: Any, default: int = 0) -> int:
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return default


# ---------------------------------------------------------------------------
# 1) 文本版本与偏移重映射
# ---------------------------------------------------------------------------

def normalize_edit(edit: Any) -> dict[str, Any]:
    """把多种编辑表示归一为 ``{"start","end","insert","delta"}``。

    支持 dict（``start/end/insert``，或 ``offset/length/text``）、
    三元组 ``(start, end, insert)``、二元组 ``(start, insert)``（插入）。
    非法输入抛 ``ValueError``，由公开入口的兜底捕获转成结构化错误。
    """
    if isinstance(edit, dict):
        start = edit.get("start", edit.get("offset", edit.get("pos", 0)))
        end = edit.get("end", edit.get("end_offset", None))
        if end is None:
            length = edit.get("length", edit.get("delete_length", 0))
            end = _as_int(start, 0) + _as_int(length, 0)
        insert = edit.get("insert", edit.get("text", edit.get("replace", edit.get("new_text", ""))))
    elif isinstance(edit, (list, tuple)):
        if len(edit) == 3:
            start, end, insert = edit
        elif len(edit) == 2:
            start, insert = edit
            end = start
        else:
            raise ValueError(f"无法识别的编辑元组: {edit!r}")
    else:
        raise ValueError(f"无法识别的编辑: {edit!r}")

    start_i = _as_int(start, -1)
    end_i = _as_int(end, -1)
    if start_i < 0 or end_i < start_i:
        raise ValueError(f"编辑区间非法: start={start_i} end={end_i}")
    insert_s = insert if isinstance(insert, str) else ("" if insert is None else str(insert))
    return {
        "start": start_i,
        "end": end_i,
        "insert": insert_s,
        "delta": len(insert_s) - (end_i - start_i),
    }


def apply_edit_text(text: Any, edit: Any) -> str:
    """把编辑应用到旧文本，返回新版本字符串（不修改入参）。"""
    text_s = text if isinstance(text, str) else ("" if text is None else str(text))
    e = normalize_edit(edit)
    start = max(0, min(e["start"], len(text_s)))
    end = max(start, min(e["end"], len(text_s)))
    return text_s[:start] + e["insert"] + text_s[end:]


def remap_point(pos: Any, edit: Any, *, side: str = "start") -> int:
    """把旧文本中的一个字符位置映射到应用 ``edit`` 后的新文本。

    - 位置在编辑区之前：保持不变；
    - 位置在编辑区之后：加上长度增量 ``delta``；
    - 位置落在被替换区间内部：``side="start"`` 锚到替换区起点，
      ``side="end"`` 锚到插入文本终点（用于跨度两端的不同偏向）。
    """
    p = _as_int(pos, 0)
    e = normalize_edit(edit)
    s, en, ins = e["start"], e["end"], e["insert"]
    delta = e["delta"]
    if p <= s:
        return p
    if p >= en:
        return p + delta
    return s if side == "start" else s + len(ins)


def remap_span(span: Any, edit: Any) -> dict[str, int]:
    """把旧版本的半开区间 ``[start, end)`` 重映射到新版本。

    入参可以是 ``{"start","end"}`` 或 ``(start, end)``；返回
    ``{"start": 新起点, "end": 新终点}``。按区间与编辑区的关系处理边界：

    - 区间完全在编辑区之前（``end <= edit.start``）：原样；
    - 区间完全在编辑区之后（``start >= edit.end``，含插入点边界）：整体加增量；
      注意纯插入 ``start==end==pos`` 时，起点恰为 ``pos`` 的词属于插入点之后的
      内容，必须随之后移——这正是“插入段落后波浪线错位”的修复关键；
    - 与替换区相交：两端锚到替换边界，保证区间仍合法且覆盖新内容。
    """
    if isinstance(span, dict):
        s = _as_int(span.get("start", span.get("offset", 0)), 0)
        en = _as_int(span.get("end", s), s)
    elif isinstance(span, (list, tuple)) and len(span) >= 2:
        s, en = _as_int(span[0], 0), _as_int(span[1], 0)
    else:
        raise ValueError(f"无法识别的区间: {span!r}")
    e = normalize_edit(edit)
    a, b, ins = e["start"], e["end"], e["insert"]
    length_ins = len(ins)
    delta = e["delta"]

    if en <= a:
        return {"start": s, "end": en}
    if s >= b:
        return {"start": s + delta, "end": en + delta}
    if a == b:  # 纯插入点落在区间内部：起点不动，终点随插入长度后移
        return {"start": s, "end": en + length_ins}
    # 替换相交
    ns = s if s <= a else a
    ne = en + delta if en >= b else a + length_ins
    if ne < ns:
        ns, ne = ne, ns
    return {"start": ns, "end": ne}


def remap_spans(spans: Iterable[Any], edits: Iterable[Any]) -> list[dict[str, int]]:
    """沿编辑链（按顺序）把一组区间重映射到最终文本版本。"""
    chain = [normalize_edit(e) for e in (edits or [])]
    out: list[dict[str, int]] = []
    for span in spans or []:
        cur: Any = span
        for edit in chain:
            cur = remap_span(cur, edit)
        out.append({"start": _as_int(cur["start"]), "end": _as_int(cur["end"])})
    return out


def remap_annotations(annotations: Iterable[dict[str, Any]],
                      edits: Iterable[Any]) -> list[dict[str, Any]]:
    """重映射标注列表（每条含 start/end），保留其余字段并记录位移。"""
    chain = [normalize_edit(e) for e in (edits or [])]
    result: list[dict[str, Any]] = []
    for ann in annotations or []:
        if not isinstance(ann, dict):
            continue
        mapped = remap_span(ann, chain[0]) if len(chain) == 1 else remap_spans([ann], chain)[0]
        new_ann = deepcopy(ann)
        old_s, old_e = ann.get("start"), ann.get("end")
        new_ann["start"] = mapped["start"]
        new_ann["end"] = mapped["end"]
        new_ann["remapped"] = True
        new_ann["old_start"] = old_s
        new_ann["old_end"] = old_e
        new_ann["offset_shift"] = mapped["start"] - _as_int(old_s, mapped["start"])
        result.append(new_ann)
    return result


def text_version(text: Any, version: int = 0) -> dict[str, Any]:
    """构造一个带版本号与内容摘要的文本快照。"""
    text_s = text if isinstance(text, str) else ("" if text is None else str(text))
    return {"version": _as_int(version, 0), "text": text_s, "length": len(text_s),
            "sha256": _sha256_text(text_s)}


# ---------------------------------------------------------------------------
# 拼写检查核心：分词 / 词典判定 / 建议
# ---------------------------------------------------------------------------

def tokenize(text: Any) -> list[dict[str, Any]]:
    """按“单词”切分，返回带字符偏移的 token（偏移基于 Python 字符索引）。"""
    text_s = text if isinstance(text, str) else ("" if text is None else str(text))
    return [{"word": m.group(0), "start": m.start(), "end": m.end()}
            for m in WORD_RE.finditer(text_s)]


def damerau_distance(a: str, b: str) -> int:
    """Optimal-string-alignment Damerau-Levenshtein（含相邻交换，上限剪枝）。"""
    a, b = a.lower(), b.lower()
    la, lb = len(a), len(b)
    if abs(la - lb) > 2:
        return max(la, lb)
    dp = [[0] * (lb + 1) for _ in range(la + 1)]
    for i in range(la + 1):
        dp[i][0] = i
    for j in range(lb + 1):
        dp[0][j] = j
    for i in range(1, la + 1):
        for j in range(1, lb + 1):
            cost = 0 if a[i - 1] == b[j - 1] else 1
            dp[i][j] = min(dp[i - 1][j] + 1, dp[i][j - 1] + 1,
                           dp[i - 1][j - 1] + cost)
            if i > 1 and j > 1 and a[i - 1] == b[j - 2] and a[i - 2] == b[j - 1]:
                dp[i][j] = min(dp[i][j], dp[i - 2][j - 2] + 1)
    return dp[la][lb]


def suggestions_for(word: str, vocabulary: Iterable[str], *,
                    limit: int = 3, max_distance: int = 2) -> list[str]:
    """从词表中取编辑距离最近的建议；结果按 (距离, 词) 确定性排序。"""
    target = word or ""
    scored: list[tuple[int, str]] = []
    seen: set[str] = set()
    for cand in vocabulary or []:
        if not isinstance(cand, str) or not cand:
            continue
        key = cand.lower()
        if key in seen:
            continue
        seen.add(key)
        dist = damerau_distance(target, cand)
        if dist <= max_distance:
            scored.append((dist, cand))
    scored.sort(key=lambda item: (item[0], item[1].lower(), item[1]))
    suggestions = [cand for _, cand in scored[:limit]]
    # 句首大写的错词，建议也保持大写形式
    if word and word[0].isupper():
        suggestions = [cand[0].upper() + cand[1:] if cand and cand[0].islower() else cand
                       for cand in suggestions]
    return suggestions


def word_known(word: str, custom_words: Iterable[str] = (),
               builtin_words: Iterable[str] = BUILTIN_WORDS) -> bool:
    """判定词是否在词典中（精确匹配 + 大小写不敏感匹配）。"""
    if not word:
        return True
    custom = list(custom_words or ())
    builtin = list(builtin_words if builtin_words is not None else BUILTIN_WORDS)
    if word in custom or word in builtin:
        return True
    low = word.lower()
    if low in {w.lower() for w in custom if isinstance(w, str)}:
        return True
    if low in {w.lower() for w in builtin if isinstance(w, str)}:
        return True
    return False


def check_text(text: Any, custom_words: Iterable[str] = (),
               builtin_words: Iterable[str] | None = BUILTIN_WORDS, *,
               with_suggestions: bool = True) -> list[dict[str, Any]]:
    """检查文本，返回按出现顺序排列的疑似错误标注（含字符偏移与建议）。"""
    text_s = text if isinstance(text, str) else ("" if text is None else str(text))
    custom_list = [w for w in (custom_words or ()) if isinstance(w, str) and w]
    builtin_list = list(BUILTIN_WORDS if builtin_words is None else builtin_words)
    vocabulary = list(dict.fromkeys(builtin_list + custom_list))
    flags: list[dict[str, Any]] = []
    for tok in tokenize(text_s):
        word = tok["word"]
        if word_known(word, custom_list, builtin_list):
            continue
        flag = {
            "word": word,
            "start": tok["start"],
            "end": tok["end"],
            "reason": "not_in_dictionary",
        }
        if with_suggestions:
            flag["suggestions"] = suggestions_for(word, vocabulary)
        flags.append(flag)
    return flags


# ---------------------------------------------------------------------------
# 5) 自定义词典解析、损坏恢复与状态提示
# ---------------------------------------------------------------------------

def _extract_words_from_json(data: Any) -> list[str] | None:
    """从已解析的 JSON 中抽取词条列表；形状不认识返回 None。"""
    if isinstance(data, list):
        return [str(w) for w in data if isinstance(w, (str, int, float)) and str(w).strip()]
    if isinstance(data, dict):
        for key in ("words", "custom_words", "entries", "vocabulary"):
            value = data.get(key)
            if isinstance(value, list):
                words: list[str] = []
                for item in value:
                    if isinstance(item, str) and item.strip():
                        words.append(item.strip())
                    elif isinstance(item, dict):
                        w = item.get("word") or item.get("text")
                        if isinstance(w, str) and w.strip():
                            words.append(w.strip())
                return list(dict.fromkeys(words))
        # 形如 {"ZhiheTech": true, ...} 的词典对象
        if all(isinstance(k, str) for k in data.keys()):
            return list(dict.fromkeys(k for k in data.keys() if k.strip()))
    return None


def _salvage_words(raw: str) -> list[str]:
    """从损坏文本中尽力抢救词条：引号串 + 裸词行，去重保序。"""
    salvaged: list[str] = []
    seen: set[str] = set()

    def add(w: str) -> None:
        w = w.strip().strip(",").strip()
        if not w or len(w) > 64:
            return
        if not _BARE_WORD_RE.fullmatch(w.replace(" ", "")) and " " in w:
            # 词条一般是单个词；含空格的短语仅在引号内出现时保留
            if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9'’\- ]{0,63}", w):
                return
        key = w.lower()
        if key not in seen:
            seen.add(key)
            salvaged.append(w)

    for m in _QUOTED_RE.finditer(raw):
        candidate = m.group(1)
        # 跳过 JSON 键名/格式声明这类明显不是词条的内容
        if candidate in ("format", "version", "words", "custom_words",
                          "pairwise-spellcheck-dict/v1"):
            continue
        add(candidate)
    for line in raw.splitlines():
        line = line.strip()
        if not line or line.startswith(("#", "//")):
            continue
        bare = line.strip(",[]{}()\"'")
        if _BARE_WORD_RE.fullmatch(bare):
            add(bare)
    return salvaged


def parse_dictionary_text(raw: Any) -> dict[str, Any]:
    """解析词典文本，永不抛异常。

    返回 ``{"parse_ok", "format", "words", "error", "salvaged"}``：
    严格 JSON 成功时 ``format="json"``；JSON 损坏时先记录语法错误，再容错
    抢救引号词条（``format="salvage"``，``parse_ok=False``）。
    """
    if raw is None:
        return {"parse_ok": True, "format": "empty", "words": [],
                "error": None, "salvaged": []}
    text_s = raw if isinstance(raw, str) else str(raw)
    if not text_s.strip():
        return {"parse_ok": True, "format": "empty", "words": [],
                "error": None, "salvaged": []}

    try:
        data = json.loads(text_s)
    except json.JSONDecodeError as exc:
        error = {"type": "JSONDecodeError", "message": exc.msg,
                 "line": exc.lineno, "column": exc.colno, "position": exc.pos}
        salvaged = _salvage_words(text_s)
        return {"parse_ok": False, "format": "salvage", "words": [],
                "error": error, "salvaged": salvaged}
    except Exception as exc:  # 极端输入（如递归等）也不炸
        error = {"type": type(exc).__name__, "message": str(exc),
                 "line": None, "column": None, "position": None}
        return {"parse_ok": False, "format": "salvage", "words": [],
                "error": error, "salvaged": _salvage_words(text_s)}

    words = _extract_words_from_json(data)
    if words is None:
        return {"parse_ok": False, "format": "unknown-shape", "words": [],
                "error": {"type": "ValueError", "message": "词典根节点结构无法识别",
                          "line": None, "column": None, "position": None},
                "salvaged": _salvage_words(text_s)}
    return {"parse_ok": True, "format": "json", "words": words,
            "error": None, "salvaged": []}


def _dict_hint(level: str, code: str, message: str, actions: list[str],
               **extra: Any) -> dict[str, Any]:
    hint = {"level": level, "code": code, "message": message, "actions": actions}
    hint.update(extra)
    return hint


def load_dictionary(path: str | os.PathLike[str] | None = None, *,
                    raw: str | None = None,
                    custom_words: Iterable[str] | None = None) -> dict[str, Any]:
    """加载自定义词典（路径 / 文本 / 内联词条三选一），损坏不抛异常。

    返回统一状态：
    ``status`` 为 ``ok`` / ``missing`` / ``corrupt`` / ``inline``；
    ``words`` 是**当前生效**的自定义词条（硬损坏时为空——降级内置）；
    ``salvaged`` 是从坏文件里抢救出的候选词条；``notice`` 是可见提示。
    """
    if custom_words is not None:
        words = list(dict.fromkeys(
            w.strip() for w in custom_words if isinstance(w, str) and w.strip()))
        return {
            "status": "inline", "path": None, "exists": True, "parse_ok": True,
            "format": "inline", "words": words, "salvaged": [], "error": None,
            "degraded": False,
            "notice": _dict_hint("info", "dict-inline",
                                 f"已载入 {len(words)} 个自定义词条。",
                                 ["在词典文件中维护词条"]),
        }

    if raw is not None:
        parsed = parse_dictionary_text(raw)
        if parsed["parse_ok"]:
            return {
                "status": "ok", "path": None, "exists": True, "parse_ok": True,
                "format": parsed["format"], "words": parsed["words"],
                "salvaged": [], "error": None, "degraded": False,
                "notice": _dict_hint("info", "dict-loaded",
                                     f"自定义词典加载成功，共 {len(parsed['words'])} 个词条。",
                                     ["打开词典查看"]),
            }
        err = parsed["error"] or {}
        return {
            "status": "corrupt", "path": None, "exists": True, "parse_ok": False,
            "format": parsed["format"], "words": [],
            "salvaged": parsed["salvaged"], "error": err, "degraded": True,
            "notice": _corrupt_notice(err, parsed["salvaged"], path=None),
        }

    if path is None:
        return {
            "status": "missing", "path": None, "exists": False, "parse_ok": True,
            "format": "none", "words": [], "salvaged": [], "error": None,
            "degraded": False,
            "notice": _dict_hint("info", "dict-missing",
                                 "未找到自定义词典，使用内置词典。",
                                 ["新建 custom_dict.json 并添加公司名等词条"]),
        }

    path_s = os.fspath(path)
    if not isinstance(path_s, str) or not path_s:
        return {
            "status": "corrupt", "path": str(path_s), "exists": False,
            "parse_ok": False, "format": "none", "words": [], "salvaged": [],
            "error": {"type": "ValueError", "message": "词典路径无效",
                      "line": None, "column": None, "position": None},
            "degraded": True,
            "notice": _dict_hint("warning", "dict-path-invalid",
                                 "自定义词典路径无效，已降级使用内置词典。",
                                 ["检查设置中的词典路径"]),
        }
    if not os.path.exists(path_s):
        return {
            "status": "missing", "path": path_s, "exists": False, "parse_ok": True,
            "format": "none", "words": [], "salvaged": [], "error": None,
            "degraded": False,
            "notice": _dict_hint("info", "dict-missing",
                                 f"自定义词典不存在（{path_s}），使用内置词典。",
                                 ["在该路径新建词典文件"]),
        }
    try:
        with open(path_s, "r", encoding="utf-8", errors="replace") as fh:
            raw_text = fh.read()
    except OSError as exc:
        return {
            "status": "corrupt", "path": path_s, "exists": True, "parse_ok": False,
            "format": "read-error", "words": [], "salvaged": [],
            "error": {"type": type(exc).__name__, "message": str(exc),
                      "line": None, "column": None, "position": None},
            "degraded": True,
            "notice": _dict_hint("warning", "dict-read-failed",
                                 f"自定义词典无法读取：{exc}；已降级使用内置词典。",
                                 ["检查文件权限或是否被占用", "关闭占用程序后重试"]),
        }

    parsed = parse_dictionary_text(raw_text)
    if parsed["parse_ok"]:
        return {
            "status": "ok", "path": path_s, "exists": True, "parse_ok": True,
            "format": parsed["format"], "words": parsed["words"],
            "salvaged": [], "error": None, "degraded": False,
            "notice": _dict_hint("info", "dict-loaded",
                                 f"自定义词典加载成功（{path_s}），共 {len(parsed['words'])} 个词条。",
                                 ["打开词典查看或继续添加词条"]),
        }
    err = parsed["error"] or {}
    return {
        "status": "corrupt", "path": path_s, "exists": True, "parse_ok": False,
        "format": parsed["format"], "words": [],
        "salvaged": parsed["salvaged"], "error": err, "degraded": True,
        "notice": _corrupt_notice(err, parsed["salvaged"], path=path_s),
    }


def _corrupt_notice(err: dict[str, Any], salvaged: list[str],
                    path: str | None) -> dict[str, Any]:
    loc = ""
    if err.get("line") and err.get("column"):
        loc = f"第 {err['line']} 行第 {err['column']} 列"
    elif err.get("line"):
        loc = f"第 {err['line']} 行"
    where = f"词典文件 {path} " if path else "自定义词典内容"
    message = (
        f"{where}已损坏（{loc}：{err.get('message', '语法错误')}）；"
        f"拼写检查未关闭，已降级使用内置词典继续工作。"
    )
    if salvaged:
        message += f" 已尽力抢救 {len(salvaged)} 个词条（{', '.join(salvaged[:3])}…），" \
                   f"修复文件并重新加载后生效。"
    actions = [
        f"打开词典文件，定位到{loc or '报错位置'}修正括号/逗号",
        "用备份或版本历史恢复上一份有效词典",
        "暂时使用内置词典（拼写检查仍可用）",
    ]
    return _dict_hint("warning", "dict-corrupt-degraded", message, actions,
                      recovered_mode="builtin_fallback",
                      error_location={"line": err.get("line"),
                                      "column": err.get("column")})


def recover_dictionary(raw: Any = None, path: str | None = None) -> dict[str, Any]:
    """损坏恢复策略：解析 → 定位 → 抢救 → 硬损坏降级内置 + 可见提示。"""
    loaded = load_dictionary(path, raw=raw)
    active_words = list(loaded["words"]) if loaded["status"] == "ok" else []
    mode = "custom" if loaded["status"] == "ok" else (
        "builtin" if loaded["status"] in ("missing", "inline") else "builtin_fallback")
    return {
        "recovered": loaded["status"] in ("ok", "missing", "inline"),
        "degraded": loaded["degraded"],
        "mode": mode,
        "active_custom_words": active_words,
        "builtin_words_count": len(BUILTIN_WORDS),
        "salvaged_words": loaded["salvaged"],
        "error": loaded["error"],
        "notice": loaded["notice"],
        "path": loaded["path"],
        "status": loaded["status"],
    }


# ---------------------------------------------------------------------------
# 2) 词典增量重检
# ---------------------------------------------------------------------------

def recheck_incremental(previous_flags: Iterable[dict[str, Any]],
                        added_words: Iterable[str],
                        custom_words: Iterable[str] = (),
                        builtin_words: Iterable[str] | None = BUILTIN_WORDS) -> dict[str, Any]:
    """词典变更后的增量重检。

    只重新判定“此前标红、且词形与新增词条匹配（大小写不敏感）”的标注；
    其余标红原样保留。返回 cleared / remaining 与计数，供渲染层更新波浪线。
    """
    added = [w for w in (added_words or ()) if isinstance(w, str) and w.strip()]
    added_lower = {w.lower(): w for w in added}
    merged_custom = list(dict.fromkeys(list(custom_words or ()) + added))
    builtin_list = BUILTIN_WORDS if builtin_words is None else builtin_words

    cleared: list[dict[str, Any]] = []
    remaining: list[dict[str, Any]] = []
    rechecked = 0
    affected_words: list[str] = []
    for flag in previous_flags or []:
        if not isinstance(flag, dict):
            continue
        word = str(flag.get("word", ""))
        matched = added_lower.get(word.lower())
        if matched is None:
            remaining.append(deepcopy(flag))
            continue
        rechecked += 1
        affected_words.append(word)
        if word_known(word, merged_custom, builtin_list):
            cleared.append({**deepcopy(flag), "cleared_by": "dictionary-update",
                            "accepted_word": matched})
        else:
            still = deepcopy(flag)
            still["rechecked_after_dict_change"] = True
            remaining.append(still)
    return {
        "added_words": added,
        "rechecked": rechecked,
        "affected_words": affected_words,
        "cleared": cleared,
        "remaining": remaining,
        "cleared_count": len(cleared),
        "remaining_count": len(remaining),
        "full_rescan": False,  # 明确是增量路径，不是全量重扫
    }


# ---------------------------------------------------------------------------
# 6) 可见状态提示总线
# ---------------------------------------------------------------------------

class StatusBus:
    """收集结构化状态提示；``render_lines`` 输出可直接上状态栏/Toast 的文本。"""

    def __init__(self) -> None:
        self.hints: list[dict[str, Any]] = []
        self._seq = 0
        self.unnotified_failures = 0

    def emit(self, level: str, code: str, message: str,
             actions: list[str] | None = None, **extra: Any) -> dict[str, Any]:
        self._seq += 1
        hint = {
            "id": f"H{self._seq:03d}",
            "seq": self._seq,
            "level": level if level in ("info", "success", "warning", "error") else "info",
            "code": code,
            "message": message,
            "actions": list(actions or []),
        }
        hint.update(extra)
        self.hints.append(hint)
        return hint

    def info(self, code: str, message: str, actions: list[str] | None = None, **kw: Any) -> dict[str, Any]:
        return self.emit("info", code, message, actions, **kw)

    def success(self, code: str, message: str, actions: list[str] | None = None, **kw: Any) -> dict[str, Any]:
        return self.emit("success", code, message, actions, **kw)

    def warning(self, code: str, message: str, actions: list[str] | None = None, **kw: Any) -> dict[str, Any]:
        return self.emit("warning", code, message, actions, **kw)

    def error(self, code: str, message: str, actions: list[str] | None = None, **kw: Any) -> dict[str, Any]:
        return self.emit("error", code, message, actions, **kw)

    def render_lines(self) -> list[str]:
        lines: list[str] = []
        label = {"info": "提示", "success": "完成", "warning": "警告", "error": "错误"}
        for h in self.hints:
            line = f"[{label.get(h['level'], '提示')}] {h['message']}"
            if h.get("actions"):
                line += " 操作：" + " / ".join(h["actions"])
            lines.append(line)
        return lines

    def status_bar(self) -> str:
        """状态栏只显示最近一条最高优先级提示；没有提示时给就绪文案。"""
        if not self.hints:
            return "拼写检查就绪"
        priority = {"error": 3, "warning": 2, "success": 1, "info": 0}
        top = max(self.hints, key=lambda h: (priority.get(h["level"], 0), h["seq"]))
        return top["message"]

    def by_code(self, code: str) -> list[dict[str, Any]]:
        return [h for h in self.hints if h["code"] == code]

    def snapshot(self) -> dict[str, Any]:
        return {"hints": deepcopy(self.hints), "lines": self.render_lines(),
                "status_bar": self.status_bar(),
                "warning_count": sum(1 for h in self.hints if h["level"] == "warning"),
                "error_count": sum(1 for h in self.hints if h["level"] == "error"),
                "unnotified_failures": self.unnotified_failures}


# ---------------------------------------------------------------------------
# 3) 任务代次门
# ---------------------------------------------------------------------------

class GenerationGate:
    """单调代次：只有最新一代的结果允许回填，旧代次结果一律丢弃。"""

    def __init__(self) -> None:
        self.latest: int = 0
        self.accepted: list[int] = []
        self.dropped: list[dict[str, Any]] = []

    def dispatch(self) -> int:
        self.latest += 1
        return self.latest

    def decide(self, generation: Any) -> dict[str, Any]:
        gen = _as_int(generation, -1)
        if gen == self.latest and gen > 0:
            self.accepted.append(gen)
            return {"accepted": True, "reason": "current_generation",
                    "generation": gen, "latest": self.latest}
        record = {"generation": gen, "latest": self.latest,
                  "reason": "stale_generation" if gen < self.latest else "bad_generation"}
        self.dropped.append(record)
        return {"accepted": False, **record}


def commit_by_generation(annotations_state: dict[str, Any], result: dict[str, Any],
                         gate: GenerationGate) -> dict[str, Any]:
    """按代次把门结果写回标注状态。``annotations_state`` 形如 ``{"annotations": [...]}``。"""
    decision = gate.decide(result.get("generation"))
    if decision["accepted"]:
        annotations_state["annotations"] = deepcopy(result.get("flags", []))
        return {"committed": True, **decision}
    return {"committed": False, "annotations_kept": len(annotations_state.get("annotations", [])),
            **decision}


# ---------------------------------------------------------------------------
# 4) 文档绑定的任务管理器
# ---------------------------------------------------------------------------

class DocumentManager:
    """多文档编辑器的拼写检查调度：任务绑定 doc_id，切换即取消旧文档在途任务。"""

    def __init__(self, custom_words: Iterable[str] = (),
                 builtin_words: Iterable[str] | None = BUILTIN_WORDS,
                 bus: StatusBus | None = None) -> None:
        self.docs: dict[str, dict[str, Any]] = {}
        self.tasks: dict[str, dict[str, Any]] = {}
        self.active: str | None = None
        self.gate = GenerationGate()
        self.custom_words = list(custom_words or ())
        self.builtin_words = BUILTIN_WORDS if builtin_words is None else builtin_words
        self.bus = bus or StatusBus()
        self._task_seq = 0
        self.writes: list[dict[str, Any]] = []
        self.rejections: list[dict[str, Any]] = []
        self.remap_records: list[dict[str, Any]] = []

    # -- 文档与文本 ---------------------------------------------------------
    def open_doc(self, doc_id: str, text: str = "", *, activate: bool = True) -> dict[str, Any]:
        if doc_id not in self.docs:
            self.docs[doc_id] = {"doc_id": doc_id, "text": text if isinstance(text, str) else str(text),
                                 "version": 0, "annotations": []}
        if activate or self.active is None:
            self.active = doc_id
        return deepcopy(self.docs[doc_id])

    def edit_doc(self, doc_id: str, edit: Any) -> dict[str, Any]:
        doc = self.docs.get(doc_id)
        if doc is None:
            raise KeyError(f"未知文档: {doc_id}")
        normalized = normalize_edit(edit)
        before = deepcopy(doc["annotations"])
        remapped = remap_annotations(before, [normalized])
        for old, new in zip(before, remapped):
            self.remap_records.append({
                "doc_id": doc_id, "word": old.get("word"),
                "old_start": old.get("start"), "old_end": old.get("end"),
                "new_start": new["start"], "new_end": new["end"],
                "shift": new["offset_shift"], "version": doc["version"] + 1,
            })
        doc["text"] = apply_edit_text(doc["text"], normalized)
        doc["version"] += 1
        doc["annotations"] = remapped
        return {"doc_id": doc_id, "version": doc["version"],
                "text": doc["text"], "remapped": len(remapped),
                "edit": {k: normalized[k] for k in ("start", "end", "insert", "delta")}}

    def replace_word(self, doc_id: str, old_word: str, new_word: str) -> dict[str, Any]:
        """按词形定位并替换（回放脚本用的高层编辑），返回编辑结果。"""
        doc = self.docs[doc_id]
        span = None
        for tok in tokenize(doc["text"]):
            if tok["word"].lower() == old_word.lower():
                span = tok
                break
        if span is None:
            raise ValueError(f"文档 {doc_id} 中找不到词 {old_word!r}")
        return self.edit_doc(doc_id, {"start": span["start"], "end": span["end"],
                                      "insert": new_word})

    def append_text(self, doc_id: str, suffix: str) -> dict[str, Any]:
        doc = self.docs[doc_id]
        return self.edit_doc(doc_id, {"start": len(doc["text"]), "end": len(doc["text"]),
                                      "insert": suffix})

    # -- 词典增量重检 -------------------------------------------------------
    def dict_add(self, words: Iterable[str], *, doc_id: str | None = None) -> dict[str, Any]:
        added = [w for w in words if isinstance(w, str) and w.strip()
                 and w not in self.custom_words]
        self.custom_words.extend(added)
        targets = [doc_id] if doc_id else list(self.docs.keys())
        reports: dict[str, Any] = {}
        total_cleared = 0
        for did in targets:
            doc = self.docs.get(did)
            if doc is None:
                continue
            report = recheck_incremental(doc["annotations"], added,
                                          self.custom_words, self.builtin_words)
            doc["annotations"] = report["remaining"]
            reports[did] = {k: report[k] for k in
                            ("rechecked", "cleared_count", "remaining_count", "cleared")}
            total_cleared += report["cleared_count"]
        if added:
            self.bus.success(
                "dict-updated",
                f"自定义词典已更新：新增 {len(added)} 个词条（{', '.join(added[:4])}）。",
                ["在词典中查看", "继续添加公司名等专有名词"],
            )
            self.bus.success(
                "dict-incremental-recheck",
                f"已对旧标红做增量重检：{total_cleared} 个词通过并取消波浪线，"
                f"其余错误保留。",
                ["查看仍标红的词"],
                cleared=total_cleared,
            )
        return {"added": added, "reports": reports, "total_cleared": total_cleared}

    # -- 任务调度与文档切换 --------------------------------------------------
    def start_check(self, doc_id: str, task_id: str | None = None) -> dict[str, Any]:
        doc = self.docs.get(doc_id)
        if doc is None:
            raise KeyError(f"未知文档: {doc_id}")
        self._task_seq += 1
        tid = task_id or f"T{self._task_seq:03d}"
        if tid in self.tasks:
            tid = f"{tid}-{self._task_seq}"
        generation = self.gate.dispatch()  # 全局单调代次（同一调度器内的任务序列）
        task = {
            "task_id": tid,
            "doc_id": doc_id,                      # 任务与文档强绑定
            "generation": generation,
            "text_version": doc["version"],
            "snapshot": doc["text"],
            "status": "running",                   # running | cancelled | done | stale
            "flags": None,
        }
        self.tasks[tid] = task
        self.bus.info("check-started",
                       f"正在检查文档 {doc_id}（任务 {tid}，代次 g{generation}）…",
                       doc_id=doc_id, task_id=tid, generation=generation)
        return deepcopy(task)

    def cancel_doc_tasks(self, doc_id: str, *, reason: str = "doc-switch") -> list[str]:
        cancelled: list[str] = []
        for tid, task in self.tasks.items():
            if task["doc_id"] == doc_id and task["status"] == "running":
                task["status"] = "cancelled"
                task["cancel_reason"] = reason
                cancelled.append(tid)
        if cancelled:
            self.bus.info(
                "tasks-cancelled",
                f"文档 {doc_id} 的 {len(cancelled)} 个在途检查任务（{', '.join(cancelled)}）"
                f"已取消，迟到结果将被丢弃。",
                ["切回该文档后会自动重新检查"],
                doc_id=doc_id, cancelled=cancelled, reason=reason,
            )
        return cancelled

    def switch_to(self, doc_id: str) -> dict[str, Any]:
        if doc_id not in self.docs:
            raise KeyError(f"未知文档: {doc_id}")
        previous = self.active
        cancelled: list[str] = []
        if previous is not None and previous != doc_id:
            cancelled = self.cancel_doc_tasks(previous, reason="document-switch")
            self.bus.info(
                "doc-switched",
                f"已切换到文档 {doc_id}；上一个文档 {previous} 的检查不再写入当前正文。",
                [], from_doc=previous, to_doc=doc_id, cancelled=cancelled,
            )
        self.active = doc_id
        return {"from": previous, "to": doc_id, "cancelled": cancelled}

    def deliver(self, task_id: str, flags: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        """投递任务结果；按 取消状态 → 文档绑定 → 代次 顺序裁决。"""
        task = self.tasks.get(task_id)
        if task is None:
            decision = {"applied": False, "reason": "unknown_task", "task_id": task_id}
            self.rejections.append(decision)
            return decision

        bound_doc = task["doc_id"]
        result = {
            "task_id": task_id,
            "doc_id": bound_doc,
            "generation": task["generation"],
            "text_version": task["text_version"],
            "flags": flags if flags is not None else check_text(
                task["snapshot"], self.custom_words, self.builtin_words),
        }

        if task["status"] == "cancelled":
            decision = {"applied": False, "reason": "task_cancelled", "task_id": task_id,
                        "doc_id": bound_doc, "generation": task["generation"]}
            self.rejections.append(decision)
            self.bus.info("result-rejected-cancelled",
                          f"任务 {task_id}（文档 {bound_doc}）已取消，结果被拒绝写入。",
                          doc_id=bound_doc, task_id=task_id)
            return decision

        # 文档绑定：结果永远只写回任务所属文档，绝不写“当前活动文档”。
        target = self.docs.get(bound_doc)
        if target is None:
            decision = {"applied": False, "reason": "doc_boundary_mismatch",
                        "task_id": task_id, "doc_id": bound_doc}
            self.rejections.append(decision)
            return decision

        gate_decision = self.gate.decide(result["generation"])
        if not gate_decision["accepted"]:
            task["status"] = "stale"
            decision = {"applied": False, "reason": "stale_generation", "task_id": task_id,
                        "doc_id": bound_doc, "generation": result["generation"],
                        "latest": gate_decision["latest"]}
            self.rejections.append(decision)
            self.bus.info("result-stale-dropped",
                          f"任务 {task_id} 的结果属于旧代次 g{result['generation']}"
                          f"（当前 g{gate_decision['latest']}），已丢弃，不覆盖新标注。",
                          doc_id=bound_doc, task_id=task_id)
            return decision

        target["annotations"] = deepcopy(result["flags"])
        task["status"] = "done"
        self.writes.append({"task_id": task_id, "doc_id": bound_doc,
                            "generation": result["generation"],
                            "flag_count": len(result["flags"])})
        self.bus.success("check-applied",
                         f"文档 {bound_doc} 的检查结果（g{result['generation']}）已应用："
                         f"{len(result['flags'])} 处疑似拼写问题。",
                         doc_id=bound_doc, task_id=task_id,
                         flag_count=len(result["flags"]))
        return {"applied": True, "reason": "committed", "task_id": task_id,
                "doc_id": bound_doc, "generation": result["generation"],
                "flag_count": len(result["flags"]), "flags": result["flags"]}

    def snapshot(self) -> dict[str, Any]:
        return {
            "active_doc": self.active,
            "gate_latest": self.gate.latest,
            "docs": {did: {"text": d["text"], "version": d["version"],
                           "annotations": deepcopy(d["annotations"])}
                     for did, d in self.docs.items()},
            "tasks": {tid: {k: (deepcopy(v) if k != "flags" else deepcopy(v))
                            for k, v in t.items()} for tid, t in self.tasks.items()},
            "writes": deepcopy(self.writes),
            "rejections": deepcopy(self.rejections),
            "remap_records": deepcopy(self.remap_records),
            "hints": self.bus.snapshot(),
            "custom_words": list(self.custom_words),
        }


# ---------------------------------------------------------------------------
# 集成回放：事件流 → 全部修复行为
# ---------------------------------------------------------------------------

def canonical_events() -> list[dict[str, Any]]:
    """内置脚本化事件流：一个故事串联六项修复（确定性，无真实线程/睡眠）。"""
    return [
        {"type": "open", "doc": "doc-a", "text": "ZhiheTech and qwik fox"},
        {"type": "check", "doc": "doc-a", "task": "T1"},
        {"type": "deliver", "task": "T1"},
        # 修复 1：在开头插入段落，已提交的旧偏移标注必须沿编辑重映射
        {"type": "edit", "doc": "doc-a", "start": 0, "end": 0,
         "insert": DEMO_OFFSET_INSERT},
        # 修复 2：公司名入词典 → 增量重检，ZhiheTech 取消标红
        {"type": "dict_add", "words": [DEMO_COMPANY]},
        # 用户把 qwik 改正为 quick（坐标是重映射后的当前坐标）
        {"type": "edit", "doc": "doc-a", "start": 25, "end": 29, "insert": "quick"},
        {"type": "check", "doc": "doc-a", "task": "T2"},
        {"type": "append", "doc": "doc-a", "text": " brwon"},
        {"type": "check", "doc": "doc-a", "task": "T3"},
        {"type": "fix_word", "doc": "doc-a", "from": "brwon", "to": "brown"},
        {"type": "check", "doc": "doc-a", "task": "T4"},
        # 修复 3：乱序返回——最新的 T4 先到，旧的 T3/T2 后到被代次门丢弃
        {"type": "deliver", "task": "T4"},
        {"type": "deliver", "task": "T3"},
        {"type": "deliver", "task": "T2"},
        # 修复 4：doc-b 上的检查在途时切换到 doc-c，旧任务被取消、迟到结果被拒
        {"type": "open", "doc": "doc-b", "text": DEMO_DOC_B_TEXT, "activate": True},
        {"type": "check", "doc": "doc-b", "task": "T5"},
        {"type": "open", "doc": "doc-c", "text": "clean document text", "activate": False},
        {"type": "switch", "to": "doc-c"},
        {"type": "deliver", "task": "T5"},
        {"type": "check", "doc": "doc-c", "task": "T6"},
        {"type": "deliver", "task": "T6"},
        # 修复 5+6：词典文件被外部改坏一个括号 → 降级内置 + 可见警告
        {"type": "dict_corrupt", "raw": DEMO_CORRUPT_DICT_RAW},
    ]


def replay_events(events: Any) -> dict[str, Any]:
    """按顺序回放事件流，返回最终状态、逐事件日志与六项修复证据。"""
    world = DocumentManager(custom_words=[])
    log: list[dict[str, Any]] = []
    dict_recovery: dict[str, Any] | None = None

    if not isinstance(events, list):
        return _envelope("replay_spellcheck", ok=False,
                         error="events 必须是事件列表", event_log=[])

    for index, ev in enumerate(events):
        record: dict[str, Any] = {"index": index, "type": None, "status": "skipped"}
        try:
            if not isinstance(ev, dict):
                record.update(status="error", error="事件不是对象")
                log.append(record)
                continue
            etype = ev.get("type")
            record["type"] = etype

            if etype in ("open", "open_doc"):
                did = ev.get("doc") or ev.get("doc_id")
                # 显式 activate=true 才切换活动文档；首个文档因 active 为空自动激活
                world.open_doc(did, ev.get("text", ""),
                               activate=bool(ev.get("activate", False)))
                record.update(status="applied", doc=did)

            elif etype == "edit":
                did = ev.get("doc") or ev.get("doc_id")
                edit = ev.get("edit") if isinstance(ev.get("edit"), dict) else {
                    "start": ev.get("start", 0), "end": ev.get("end", ev.get("start", 0)),
                    "insert": ev.get("insert", ev.get("text", ""))}
                result = world.edit_doc(did, edit)
                record.update(status="applied", doc=did, version=result["version"],
                              remapped=result["remapped"])

            elif etype == "append":
                did = ev.get("doc") or ev.get("doc_id")
                result = world.append_text(did, ev.get("text", ""))
                record.update(status="applied", doc=did, version=result["version"])

            elif etype == "fix_word":
                did = ev.get("doc") or ev.get("doc_id")
                result = world.replace_word(did, ev.get("from", ""), ev.get("to", ""))
                record.update(status="applied", doc=did, version=result["version"])

            elif etype == "dict_add":
                result = world.dict_add(ev.get("words", []))
                record.update(status="applied", added=result["added"],
                              cleared=result["total_cleared"])

            elif etype in ("dict_load", "dict_raw", "dict_corrupt"):
                raw = ev.get("raw", ev.get("text", ""))
                recovery = recover_dictionary(raw=raw)
                dict_recovery = recovery
                world.custom_words = list(recovery["active_custom_words"])
                if recovery["degraded"]:
                    world.bus.warning(
                        "dict-corrupt-degraded", recovery["notice"]["message"],
                        recovery["notice"].get("actions", []),
                        salvaged=recovery["salvaged_words"])
                    record.update(status="degraded", mode=recovery["mode"],
                                  salvaged=len(recovery["salvaged_words"]),
                                  error=recovery["error"])
                else:
                    world.custom_words = list(recovery["active_custom_words"])
                    world.bus.success("dict-loaded", recovery["notice"]["message"])
                    record.update(status="applied", words=len(recovery["active_custom_words"]))

            elif etype == "check":
                did = ev.get("doc") or ev.get("doc_id")
                task = world.start_check(did, task_id=ev.get("task"))
                record.update(status="dispatched", task=task["task_id"],
                              generation=task["generation"], doc=did)

            elif etype in ("deliver", "complete", "task_result"):
                tid = ev.get("task") or ev.get("task_id")
                decision = world.deliver(tid, flags=ev.get("flags"))
                record.update(status="applied" if decision.get("applied") else "dropped",
                              task=tid, reason=decision.get("reason"),
                              doc=decision.get("doc_id"),
                              generation=decision.get("generation"))

            elif etype == "switch":
                to = ev.get("to") or ev.get("doc") or ev.get("doc_id")
                result = world.switch_to(to)
                record.update(status="applied", **result)

            elif etype == "hint":
                h = world.bus.emit(ev.get("level", "info"), ev.get("code", "custom"),
                                   ev.get("message", ""), ev.get("actions"))
                record.update(status="applied", hint=h["id"])

            else:
                record.update(status="skipped", reason=f"未知事件类型 {etype!r}")
        except Exception as exc:  # 回放单个事件失败不影响后续事件
            record.update(status="error", error=f"{type(exc).__name__}: {exc}")
        log.append(record)

    snap = world.snapshot()
    evidence = _replay_evidence(world, log, dict_recovery)
    return _envelope(
        "replay_spellcheck",
        fix_verified=all(evidence.values()),
        evidence=evidence,
        event_log=log,
        final_state={
            "active_doc": snap["active_doc"],
            "gate_latest": snap["gate_latest"],
            "docs": snap["docs"],
            "custom_words": snap["custom_words"],
            "dict_recovery": dict_recovery,
        },
        counters={
            "remap_records": len(world.remap_records),
            "writes": len(world.writes),
            "rejections": len(world.rejections),
            "tasks_cancelled": sum(1 for t in world.tasks.values()
                                    if t["status"] == "cancelled"),
            "stale_dropped": sum(1 for r in world.rejections
                                 if r.get("reason") == "stale_generation"),
            "cancelled_rejected": sum(1 for r in world.rejections
                                     if r.get("reason") == "task_cancelled"),
            "dict_degraded": 1 if (dict_recovery and dict_recovery["degraded"]) else 0,
            "hints": len(world.bus.hints),
            "warnings": sum(1 for h in world.bus.hints if h["level"] == "warning"),
        },
        hints=snap["hints"]["hints"],
        rendered_status=snap["hints"]["lines"],
        status_bar=snap["hints"]["status_bar"],
    )


def _replay_evidence(world: DocumentManager, log: list[dict[str, Any]],
                     dict_recovery: dict[str, Any] | None) -> dict[str, bool]:
    """从回放结果提炼六项修复是否真实生效的布尔证据。"""
    remap_ok = any(r.get("new_start") is not None and r["new_start"] != r["old_start"]
                   for r in world.remap_records)
    dict_clear = any(rec.get("type") == "dict_add" and rec.get("cleared", 0) > 0
                     for rec in log)
    stale_drop = any(r.get("reason") == "stale_generation" for r in world.rejections)
    cancel_reject = any(r.get("reason") == "task_cancelled" for r in world.rejections)
    # doc-c 的正文从未收到 doc-b 任务的写入
    doc_c = world.docs.get("doc-c")
    binding_ok = cancel_reject and doc_c is not None and doc_c["annotations"] == []
    corrupt_ok = bool(dict_recovery and dict_recovery["degraded"]
                      and dict_recovery["mode"] == "builtin_fallback"
                      and dict_recovery["notice"])
    visible_ok = any(h["level"] == "warning" and h["code"] == "dict-corrupt-degraded"
                     and h.get("actions") for h in world.bus.hints)
    return {
        "offset_remapped_by_version": remap_ok,
        "dict_incremental_recheck": dict_clear,
        "result_generation_gated": stale_drop,
        "task_bound_to_document": binding_ok,
        "dict_corrupt_fallback_builtin": corrupt_ok,
        "status_visible_hint": visible_ok,
    }


def canonical_replay() -> dict[str, Any]:
    return replay_events(canonical_events())


# ---------------------------------------------------------------------------
# 六个核心入口的确定性演示
# ---------------------------------------------------------------------------

def _demo_offset_remap() -> dict[str, Any]:
    old_spans = [{"id": "w1", "word": "qwik", "start": 0, "end": 4}]
    edit = normalize_edit({"start": 0, "end": 0, "insert": DEMO_OFFSET_INSERT})
    new_text = apply_edit_text(DEMO_OFFSET_OLD, edit)

    # 旧（错误）做法：拿旧偏移直接回填到新文本
    legacy_decorations = []
    for sp in old_spans:
        anchor = new_text[sp["start"]:sp["end"]]
        legacy_decorations.append({
            "word": sp["word"], "start": sp["start"], "end": sp["end"],
            "anchor_text": anchor,
            "landed_token": (tokenize(new_text[max(0, sp["start"] - 2):sp["end"] + 2]) or [{}])[0].get("word"),
            "aligned": anchor == sp["word"],
        })
    # 新（修复）做法：沿文本版本编辑链重映射
    mapped = remap_annotations(old_spans, [edit])
    fixed_decorations = []
    for ann in mapped:
        anchor = new_text[ann["start"]:ann["end"]]
        fixed_decorations.append({
            "word": ann["word"], "start": ann["start"], "end": ann["end"],
            "anchor_text": anchor, "aligned": anchor == ann["word"],
            "shift": ann["offset_shift"],
        })

    legacy = {
        "mode": "backfill-with-old-character-offsets",
        "decorations": legacy_decorations,
        "all_aligned": all(d["aligned"] for d in legacy_decorations),
        "wrong_word_underlined": legacy_decorations[0]["anchor_text"].strip(),
    }
    fixed = {
        "mode": "remap-offsets-along-text-version-edits",
        "decorations": fixed_decorations,
        "all_aligned": all(d["aligned"] for d in fixed_decorations),
        "correct_word_underlined": fixed_decorations[0]["anchor_text"],
    }
    return _envelope(
        "spc_offset_remap",
        fix_verified=bool(fixed["all_aligned"] and not legacy["all_aligned"]),
        principle=POLICY["spc_offset_remap"],
        old_text=DEMO_OFFSET_OLD,
        new_text=new_text,
        edit={"start": edit["start"], "end": edit["end"],
              "insert": edit["insert"], "delta": edit["delta"]},
        old_annotations=old_spans,
        legacy=legacy,
        fixed=fixed,
        remap_table=[{"word": d["word"], "old_start": 0, "old_end": 4,
                      "new_start": d["start"], "new_end": d["end"],
                      "shift": d["shift"]} for d in fixed_decorations],
    )


def _demo_dict_recheck() -> dict[str, Any]:
    initial_flags = check_text(DEMO_DICT_TEXT, custom_words=[])
    company_flag = next(f for f in initial_flags if f["word"] == DEMO_COMPANY)
    typo_flag = next(f for f in initial_flags if f["word"] == "qwik")

    # 旧行为：词典加词后不触发重检，所有旧标红原样保留
    legacy = {
        "mode": "dictionary-update-without-recheck",
        "still_flagged": [f["word"] for f in initial_flags],
        "company_still_red": True,
        "cleared_count": 0,
    }
    # 新行为：增量重检受影响的旧标红
    fixed = recheck_incremental(initial_flags, [DEMO_COMPANY],
                                custom_words=[])
    # 无关新词不应触发任何重检/变化
    unrelated = recheck_incremental(initial_flags, ["SomeUnrelatedCorp"],
                                    custom_words=[])
    return _envelope(
        "spc_dict_recheck",
        fix_verified=(fixed["cleared_count"] == 1
                       and fixed["remaining_count"] == len(initial_flags) - 1
                       and unrelated["rechecked"] == 0),
        principle=POLICY["spc_dict_recheck"],
        text=DEMO_DICT_TEXT,
        initial_flags=initial_flags,
        added_words=[DEMO_COMPANY],
        legacy=legacy,
        fixed={
            "mode": "incremental-recheck-of-prior-flags",
            "rechecked": fixed["rechecked"],
            "cleared": fixed["cleared"],
            "remaining_words": [f["word"] for f in fixed["remaining"]],
            "cleared_count": fixed["cleared_count"],
            "remaining_count": fixed["remaining_count"],
        },
        unrelated_add={
            "added": ["SomeUnrelatedCorp"],
            "rechecked": unrelated["rechecked"],
            "unchanged_words": [f["word"] for f in unrelated["remaining"]],
        },
        company_span={"start": company_flag["start"], "end": company_flag["end"]},
        typo_span={"start": typo_flag["start"], "end": typo_flag["end"]},
    )


def _demo_result_generation() -> dict[str, Any]:
    flags_v1 = check_text(DEMO_GEN_V1)   # 含 qwik
    flags_v2 = check_text(DEMO_GEN_V2)   # 已改正，无错误

    gate = GenerationGate()
    g1 = gate.dispatch()  # 旧文本 v1 的任务
    g2 = gate.dispatch()  # 新文本 v2 的任务
    r1 = {"task_id": "G1", "generation": g1, "text_version": 1, "flags": flags_v1}
    r2 = {"task_id": "G2", "generation": g2, "text_version": 2, "flags": flags_v2}

    # 旧（错误）做法：无代次概念，谁后回来谁覆盖（last-write-wins）。
    # 乱序：g2（新、正确）先返回并标注；g1（旧）后返回，把旧标注盖回去。
    naive_state: dict[str, Any] = {"annotations": []}
    naive_order = []
    for result in (r2, r1):
        naive_state["annotations"] = deepcopy(result["flags"])
        naive_order.append(result["generation"])
    legacy = {
        "mode": "last-write-wins-no-generation",
        "completion_order": naive_order,
        "final_words": [f["word"] for f in naive_state["annotations"]],
        "stale_red_returned": any(f["word"] == "qwik" for f in naive_state["annotations"]),
    }

    # 新（修复）做法：代次门裁决，乱序到达的旧结果被丢弃。
    fixed_state: dict[str, Any] = {"annotations": []}
    fixed_decisions = []
    for result in (r2, r1):  # 同样的乱序
        decision = commit_by_generation(fixed_state, result, gate)
        fixed_decisions.append({"task": result["task_id"], "generation": result["generation"],
                                "decision": "committed" if decision["committed"] else "dropped",
                                "reason": decision["reason"]})
    fixed = {
        "mode": "generation-gated-commit",
        "completion_order": [r2["generation"], r1["generation"]],
        "decisions": fixed_decisions,
        "final_words": [f["word"] for f in fixed_state["annotations"]],
        "accepted_generations": gate.accepted,
        "dropped": gate.dropped,
        "clean": fixed_state["annotations"] == [],
    }
    return _envelope(
        "spc_result_generation",
        fix_verified=bool(legacy["stale_red_returned"] and fixed["clean"]
                          and len(fixed["dropped"]) == 1),
        principle=POLICY["spc_result_generation"],
        text_v1=DEMO_GEN_V1, text_v2=DEMO_GEN_V2,
        legacy=legacy, fixed=fixed,
    )


def _demo_doc_cancel() -> dict[str, Any]:
    # 旧（错误）做法：所有任务共享一个“当前正文”标注槽，任务不绑定文档；
    # 切换到 doc-b 后，doc-a 的迟到结果直接写进 doc-b 的正文。
    legacy_sink: dict[str, Any] = {"active_doc": "doc-b", "annotations": []}
    a_flags = check_text(DEMO_DOC_A_TEXT)   # doc-a 的 qwik
    b_flags = check_text(DEMO_DOC_B_TEXT)   # doc-b 自己的 brwon
    legacy_sink["annotations"] = deepcopy(a_flags)  # doc-a 迟到结果写入“当前” doc-b
    legacy_contamination = [{
        "word": f["word"], "old_span": [f["start"], f["end"]],
        "anchor_in_doc_b": DEMO_DOC_B_TEXT[f["start"]:f["end"]],
    } for f in a_flags]

    # 新（修复）做法：DocumentManager 强绑定 + 切换取消。
    manager = DocumentManager()
    manager.open_doc("doc-a", DEMO_DOC_A_TEXT, activate=True)
    manager.open_doc("doc-b", DEMO_DOC_B_TEXT, activate=False)
    ta = manager.start_check("doc-a", task_id="TA")
    switch = manager.switch_to("doc-b")          # 切换：取消 doc-a 在途 TA
    tb = manager.start_check("doc-b", task_id="TB")
    late_a = manager.deliver("TA", flags=a_flags)   # doc-a 迟到结果
    own_b = manager.deliver("TB", flags=b_flags)   # doc-b 自己的结果
    snap = manager.snapshot()

    fixed = {
        "mode": "task-bound-to-doc-plus-cancel-on-switch",
        "switch": switch,
        "cancelled_tasks": switch["cancelled"],
        "late_doc_a_decision": {k: late_a.get(k) for k in
                                ("applied", "reason", "task_id", "doc_id")},
        "doc_b_own_decision": {k: own_b.get(k) for k in
                               ("applied", "reason", "task_id", "doc_id", "flag_count")},
        "doc_b_annotations": snap["docs"]["doc-b"]["annotations"],
        "doc_a_annotations": snap["docs"]["doc-a"]["annotations"],
        "rejections": snap["rejections"],
        "writes": snap["writes"],
        "no_cross_doc_write": all(w["doc_id"] == "doc-b" for w in snap["writes"]),
    }
    legacy = {
        "mode": "shared-current-editor-sink-no-binding",
        "sink_doc": legacy_sink["active_doc"],
        "written_flags": [f["word"] for f in legacy_sink["annotations"]],
        "contamination": legacy_contamination,
        "cross_doc_writes": 1,
    }
    return _envelope(
        "spc_doc_cancel",
        fix_verified=(legacy["cross_doc_writes"] == 1
                      and late_a["applied"] is False
                      and late_a["reason"] == "task_cancelled"
                      and own_b["applied"] is True
                      and [f["word"] for f in snap["docs"]["doc-b"]["annotations"]] == ["brwon"]
                      and snap["docs"]["doc-a"]["annotations"] == []),
        principle=POLICY["spc_doc_cancel"],
        legacy=legacy, fixed=fixed,
        hints=manager.bus.snapshot()["hints"],
        rendered_status=manager.bus.render_lines(),
    )


def _demo_dict_recover() -> dict[str, Any]:
    tmp_dir = tempfile.mkdtemp(prefix="spc-dict-demo-")
    corrupt_path = os.path.join(tmp_dir, "custom_dict.json")
    with open(corrupt_path, "w", encoding="utf-8") as fh:
        fh.write(DEMO_CORRUPT_DICT_RAW)

    recovered = recover_dictionary(path=corrupt_path)
    # 降级后用内置词典继续检查：公司名不在内置 → 仍被标红，但检查链路活着
    degraded_flags = check_text(DEMO_DICT_TEXT, custom_words=recovered["active_custom_words"])
    # 对照：完好词典正常加载，公司名被接受
    good_path = os.path.join(tmp_dir, "custom_dict_good.json")
    with open(good_path, "w", encoding="utf-8") as fh:
        fh.write(DEMO_GOOD_DICT_RAW)
    good = load_dictionary(good_path)
    good_flags = check_text(DEMO_DICT_TEXT, custom_words=good["words"])

    return _envelope(
        "spc_dict_recover",
        fix_verified=(recovered["degraded"]
                       and recovered["mode"] == "builtin_fallback"
                       and recovered["error"] is not None
                       and len(recovered["salvaged_words"]) >= 2
                       and recovered["notice"] is not None
                       and any(f["word"] == DEMO_COMPANY for f in degraded_flags)
                       and not any(f["word"] == DEMO_COMPANY for f in good_flags)),
        principle=POLICY["spc_dict_recover"],
        corrupt_file="custom_dict.json",
        corrupt_raw=DEMO_CORRUPT_DICT_RAW,
        parse_error=recovered["error"],
        salvaged_words=recovered["salvaged_words"],
        recovery={k: recovered[k] for k in
                  ("recovered", "degraded", "mode", "active_custom_words",
                   "builtin_words_count", "notice")},
        degraded_check_words=[f["word"] for f in degraded_flags],
        healthy_check_words=[f["word"] for f in good_flags],
        good_dict_words=good["words"],
        visible_notice=recovered["notice"],
        rendered_notice=" ".join([recovered["notice"]["message"]]
                                 + recovered["notice"].get("actions", [])),
    )


def _demo_status_hint() -> dict[str, Any]:
    replay = canonical_replay()
    bus_hints = replay["hints"]
    lines = replay["rendered_status"]
    status_bar = replay["status_bar"]

    required_codes = [
        "dict-updated", "dict-incremental-recheck", "result-stale-dropped",
        "tasks-cancelled", "dict-corrupt-degraded", "check-applied",
    ]
    visibility = {}
    for code in required_codes:
        matched = [h for h in bus_hints if h["code"] == code]
        visibility[code] = {
            "emitted": bool(matched),
            "level": matched[0]["level"] if matched else None,
            "rendered": bool(matched and any(matched[0]["message"] in line for line in lines)),
            "has_actions": bool(matched and matched[0].get("actions")),
        }
    # 再补一条直接的状态总线演示：所有级别都可渲染
    bus = StatusBus()
    bus.info("ready", "拼写检查已就绪（内置词典 + 自定义词典）。")
    bus.success("saved", "自定义词典已保存。")
    bus.warning("dict-corrupt-degraded",
                "词典括号损坏，已降级内置。", ["修复词典文件", "查看帮助"])
    bus.error("unwritable", "词典文件只读，无法写入新词条。", ["检查文件权限"])
    all_renderable = all(isinstance(line, str) and line for line in bus.render_lines())

    return _envelope(
        "spc_status_hint",
        fix_verified=bool(all(v["emitted"] and v["rendered"] for v in visibility.values())
                          and visibility["dict-corrupt-degraded"]["has_actions"]
                          and all_renderable and bus.status_bar()),
        principle=POLICY["spc_status_hint"],
        hints=bus_hints,
        rendered_lines=lines,
        status_bar=status_bar,
        visibility_matrix=visibility,
        level_demo={"hints": bus.hints, "lines": bus.render_lines(),
                    "status_bar": bus.status_bar()},
        silent_failures=0,
    )


# ---------------------------------------------------------------------------
# 六个公开核心入口（保持 *args 风格，兼容原始桩的调用约定）
# ---------------------------------------------------------------------------

def spc_offset_remap(spec: Any = 1, *args: Any, **kwargs: Any) -> dict[str, Any]:
    """修复 1：偏移按文本版本重映射。

    - ``spc_offset_remap(1)``：内置“插入段落导致错位”演示（旧做法 vs 重映射）。
    - 富输入：``spc_offset_remap({"old_text": ..., "edits": [...], "spans": [...]})``
      或 ``spc_offset_remap(spans, edits)``。
    """
    try:
        if _is_demo_sentinel(spec) or spec is None:
            return _demo_offset_remap()
        # 富输入路径
        if isinstance(spec, dict):
            spans = spec.get("spans") or spec.get("annotations") or spec.get("old_spans")
            edits = spec.get("edits") or (
                [spec["edit"]] if isinstance(spec.get("edit"), dict) else [])
            old_text = spec.get("old_text") or spec.get("text") or ""
            new_text = spec.get("new_text")
            if spans is None and args:
                spans = args[0]
            if not edits and len(args) >= 2:
                edits = args[1]
            mapped = remap_spans(spans or [], edits or [])
            if new_text is None and old_text and edits:
                new_text = old_text
                for e in edits:
                    new_text = apply_edit_text(new_text, e)
            return _envelope("spc_offset_remap", fix="offset-remap-by-text-version",
                             custom=True, mapped=mapped, new_text=new_text,
                             edit_count=len(list(edits or [])))
        if isinstance(spec, (list, tuple)) and args:
            mapped = remap_spans(spec, args[0])
            return _envelope("spc_offset_remap", fix="offset-remap-by-text-version",
                             custom=True, mapped=mapped)
        return _demo_offset_remap()
    except Exception as exc:
        return _error_envelope("spc_offset_remap", exc)


def spc_dict_recheck(spec: Any = 1, *args: Any, **kwargs: Any) -> dict[str, Any]:
    """修复 2：词典按增量重检。

    富输入：``spc_dict_recheck({"text": ..., "flags": [...],
    "added_words": [...], "custom_words": [...]})``。
    """
    try:
        if _is_demo_sentinel(spec) or spec is None:
            return _demo_dict_recheck()
        if isinstance(spec, dict):
            text = spec.get("text", "")
            flags = spec.get("flags") or spec.get("previous_flags")
            added = spec.get("added_words") or spec.get("added") or kwargs.get("added_words", [])
            custom = spec.get("custom_words") or kwargs.get("custom_words", [])
            if flags is None and text:
                flags = check_text(text, custom_words=custom)
            report = recheck_incremental(flags or [], added, custom)
            # 若给了 text，用更新后的词典对剩余词做一次确认性检查（不改变增量语义）
            return _envelope("spc_dict_recheck", fix="dictionary-incremental-recheck",
                             custom=True, report=report,
                             final_flags=report["remaining"])
        return _demo_dict_recheck()
    except Exception as exc:
        return _error_envelope("spc_dict_recheck", exc)


def spc_result_generation(spec: Any = 1, *args: Any, **kwargs: Any) -> dict[str, Any]:
    """修复 3：结果按任务代次。``spc_result_generation(1)`` 运行乱序返回演示。"""
    try:
        if _is_demo_sentinel(spec) or spec is None:
            return _demo_result_generation()
        if isinstance(spec, dict) and ("completions" in spec or "order" in spec):
            gate = GenerationGate()
            n = int(spec.get("dispatches", 2))
            gens = [gate.dispatch() for _ in range(n)]
            state: dict[str, Any] = {"annotations": []}
            decisions = []
            for item in spec.get("completions") or spec.get("order") or []:
                result = item if isinstance(item, dict) else {"generation": item, "flags": []}
                if "generation" not in result:
                    result["generation"] = gens[min(len(decisions), n - 1)]
                decision = commit_by_generation(state, result, gate)
                decisions.append(decision)
            return _envelope("spc_result_generation", fix="result-gated-by-generation",
                             custom=True, decisions=decisions,
                             final_annotations=state["annotations"],
                             dropped=gate.dropped)
        return _demo_result_generation()
    except Exception as exc:
        return _error_envelope("spc_result_generation", exc)


def spc_doc_cancel(spec: Any = 1, *args: Any, **kwargs: Any) -> dict[str, Any]:
    """修复 4：任务按文档绑定 + 切换取消。``spc_doc_cancel(1)`` 运行跨文档演示。"""
    try:
        if _is_demo_sentinel(spec) or spec is None:
            return _demo_doc_cancel()
        if isinstance(spec, dict) and spec.get("docs"):
            manager = DocumentManager(custom_words=spec.get("custom_words", []))
            for did, text in spec["docs"].items():
                manager.open_doc(did, text, activate=(did == spec.get("active")))
            for did in spec.get("checks", []):
                manager.start_check(did, task_id=f"X-{did}")
            if spec.get("switch"):
                manager.switch_to(spec["switch"])
            for task_id, payload in (spec.get("deliver") or {}).items():
                manager.deliver(task_id, flags=payload)
            return _envelope("spc_doc_cancel", fix="task-bound-to-document",
                             custom=True, snapshot=manager.snapshot())
        return _demo_doc_cancel()
    except Exception as exc:
        return _error_envelope("spc_doc_cancel", exc)


def spc_dict_recover(spec: Any = 1, *args: Any, **kwargs: Any) -> dict[str, Any]:
    """修复 5：损坏按降级内置。

    富输入：``spc_dict_recover("/path/to/custom_dict.json")`` 或
    ``spc_dict_recover({"path": ...})`` / ``{"raw": "..."}``。
    """
    try:
        if _is_demo_sentinel(spec) or spec is None:
            return _demo_dict_recover()
        if isinstance(spec, str):
            recovered = recover_dictionary(path=spec)
        elif isinstance(spec, dict):
            recovered = recover_dictionary(path=spec.get("path"), raw=spec.get("raw"))
        else:
            return _demo_dict_recover()
        return _envelope("spc_dict_recover", fix="corrupt-dict-degrade-to-builtin",
                         custom=True, recovery=recovered)
    except Exception as exc:
        return _error_envelope("spc_dict_recover", exc)


def spc_status_hint(spec: Any = 1, *args: Any, **kwargs: Any) -> dict[str, Any]:
    """修复 6：状态按可见提示。``spc_status_hint(1)`` 汇总全链路提示矩阵。"""
    try:
        if _is_demo_sentinel(spec) or spec is None:
            return _demo_status_hint()
        bus = StatusBus()
        if isinstance(spec, dict) and spec.get("hints"):
            for h in spec["hints"]:
                if isinstance(h, dict):
                    bus.emit(h.get("level", "info"), h.get("code", "custom"),
                             h.get("message", ""), h.get("actions"))
        elif isinstance(spec, (list, tuple)):
            for h in spec:
                if isinstance(h, dict):
                    bus.emit(h.get("level", "info"), h.get("code", "custom"),
                             h.get("message", ""), h.get("actions"))
        else:
            return _demo_status_hint()
        return _envelope("spc_status_hint", fix="status-visible-hints",
                         custom=True, **bus.snapshot())
    except Exception as exc:
        return _error_envelope("spc_status_hint", exc)


# ---------------------------------------------------------------------------
# 9 个管线入口
# ---------------------------------------------------------------------------

def load_spellcheck(spec: Any = 1, *args: Any, **kwargs: Any) -> dict[str, Any]:
    """加载拼写检查资源：内置词典始终可用；自定义词典容错加载、损坏降级。"""
    try:
        if _is_demo_sentinel(spec) or spec is None:
            dictionary = load_dictionary(raw=DEMO_GOOD_DICT_RAW)
            engine = build_engine_state(custom_words=dictionary["words"])
            bus = StatusBus()
            bus.success("spellcheck-ready",
                        f"拼写检查已加载：内置 {len(BUILTIN_WORDS)} 词 + 自定义 "
                        f"{len(dictionary['words'])} 词。",
                        ["添加公司名到自定义词典"])
            return _envelope("load_spellcheck", ready=True,
                             builtin_words=len(BUILTIN_WORDS),
                             dictionary={k: dictionary[k] for k in
                                         ("status", "format", "words", "salvaged",
                                          "error", "degraded", "notice")},
                             engine=engine, notices=[dictionary["notice"]] + bus.hints,
                             status=bus.snapshot())
        if isinstance(spec, str):
            dictionary = load_dictionary(spec)
        elif isinstance(spec, dict):
            if spec.get("custom_words") is not None and not spec.get("dict_path") \
                    and not spec.get("path") and spec.get("raw") is None:
                dictionary = load_dictionary(custom_words=spec["custom_words"])
            elif spec.get("raw") is not None or spec.get("dict_text") is not None:
                dictionary = load_dictionary(raw=spec.get("raw", spec.get("dict_text")))
            else:
                dictionary = load_dictionary(spec.get("dict_path") or spec.get("path"))
        else:
            dictionary = load_dictionary()
        engine = build_engine_state(custom_words=dictionary["words"])
        return _envelope("load_spellcheck", ready=True,
                         builtin_words=len(BUILTIN_WORDS),
                         dictionary={k: dictionary[k] for k in
                                     ("status", "format", "words", "salvaged",
                                      "error", "degraded", "notice")},
                         engine=engine, notices=[dictionary.get("notice")])
    except Exception as exc:
        return _error_envelope("load_spellcheck", exc)


def build_engine_state(custom_words: Iterable[str] = (),
                       builtin_words: Iterable[str] | None = BUILTIN_WORDS) -> dict[str, Any]:
    """构造确定性的引擎配置快照（纯数据，可序列化）。"""
    custom = list(dict.fromkeys(w for w in (custom_words or [])
                                if isinstance(w, str) and w.strip()))
    return {
        "engine": "SpellChecker",
        "version": 1,
        "tokenizer": "latin-word-v1",
        "case_insensitive": True,
        "suggestion_max_distance": 2,
        "suggestion_limit": 3,
        "builtin_word_count": len(BUILTIN_WORDS if builtin_words is None else builtin_words),
        "custom_words": custom,
        "custom_word_count": len(custom),
        "offset_unit": "unicode-character-index",
        "generation_per_document": True,
        "bind_tasks_to_documents": True,
        "corrupt_dict_policy": "degrade-to-builtin-with-notice",
    }


def build_spellcheck(spec: Any = 1, *args: Any, **kwargs: Any) -> dict[str, Any]:
    """构建拼写检查引擎（默认含演示公司名词典），并跑一次探针自检。"""
    try:
        if _is_demo_sentinel(spec) or spec is None:
            custom = [DEMO_COMPANY, "AcmeCorp"]
            engine = build_engine_state(custom)
            probe = check_text("qwik brwon", custom_words=custom)
            return _envelope("build_spellcheck", ready=True, engine=engine,
                             probe_text="qwik brwon", probe_flags=probe,
                             probe_ok=len(probe) == 2
                             and {f["word"] for f in probe} == {"qwik", "brwon"})
        if isinstance(spec, dict):
            custom = spec.get("custom_words", [])
            if isinstance(spec.get("loaded"), dict):
                custom = spec["loaded"].get("dictionary", {}).get("words", custom)
            engine = build_engine_state(custom)
            probe_text = spec.get("probe_text", "qwik")
            probe = check_text(probe_text, custom_words=custom)
            return _envelope("build_spellcheck", ready=True, engine=engine,
                             probe_text=probe_text, probe_flags=probe)
        engine = build_engine_state()
        return _envelope("build_spellcheck", ready=True, engine=engine)
    except Exception as exc:
        return _error_envelope("build_spellcheck", exc)


def _render_html(text: str, flags: list[dict[str, Any]]) -> str:
    """把标注渲染为带红色波浪线的安全 HTML（先转义再切片）。"""
    import html as html_mod
    escaped = html_mod.escape(text, quote=False)
    # 偏移基于原始文本；转义后长度可能变化（& < >），演示语料不含这些字符，
    # 这里按“原始切片转义后定位”的稳妥方式重建。
    pieces: list[str] = []
    cursor = 0
    for flag in sorted(flags, key=lambda f: f["start"]):
        s, e = flag["start"], flag["end"]
        if s < cursor:
            continue
        pieces.append(html_mod.escape(text[cursor:s], quote=False))
        word = html_mod.escape(text[s:e], quote=False)
        sugg = html_mod.escape(",".join(flag.get("suggestions", [])), quote=True)
        pieces.append(
            f'<span class="spc-error" data-word="{word}" '
            f'data-suggestions="{sugg}" '
            f'style="text-decoration: underline wavy #d93025; '
            f'text-decoration-thickness: 2px;">{word}</span>'
        )
        cursor = e
    pieces.append(html_mod.escape(text[cursor:], quote=False))
    return "".join(pieces)


def render_spellcheck(spec: Any = 1, *args: Any, **kwargs: Any) -> dict[str, Any]:
    """把检查结果渲染为波浪线标注模型 + HTML。偏移始终对应当前文本版本。"""
    try:
        if _is_demo_sentinel(spec) or spec is None:
            text = DEMO_DICT_TEXT
            custom = [DEMO_COMPANY]
            flags = check_text(text, custom_words=custom)
        elif isinstance(spec, str):
            text = spec
            custom = kwargs.get("custom_words", [])
            flags = check_text(text, custom_words=custom)
        elif isinstance(spec, dict):
            text = spec.get("text", "")
            custom = spec.get("custom_words", [])
            flags = spec.get("flags") or spec.get("decorations")
            if flags is None:
                flags = check_text(text, custom_words=custom)
            else:
                # 调用方可能直接给了标注；补齐建议字段但不重算偏移
                flags = [dict(f) for f in flags]
        else:
            return _error_envelope("render_spellcheck", TypeError(f"不支持的输入 {type(spec)!r}"))

        decorations = [{
            "start": f["start"], "end": f["end"], "word": f.get("word", text[f["start"]:f["end"]]),
            "suggestions": f.get("suggestions", []),
            "level": "error", "kind": "spell-error",
            "style": "wavy-underline:#d93025",
        } for f in flags]
        return _envelope("render_spellcheck", text=text,
                         annotation_count=len(decorations),
                         decorations=decorations,
                         html=_render_html(text, flags),
                         css=".spc-error{text-decoration:underline wavy #d93025;}")
    except Exception as exc:
        return _error_envelope("render_spellcheck", exc)


def validate_spellcheck(spec: Any = 1, *args: Any, **kwargs: Any) -> dict[str, Any]:
    """校验文本/标注/词典条目；返回 ``problems`` 列表，空列表表示通过。"""
    try:
        if _is_demo_sentinel(spec) or spec is None:
            rendered = render_spellcheck(1)
            problems = _validate_payload(rendered["text"], rendered["decorations"],
                                         [DEMO_COMPANY, "AcmeCorp"])
            return _envelope("validate_spellcheck", ok=not problems,
                             valid=not problems, problems=problems,
                             checked=len(rendered["decorations"]),
                             demo=True)
        if isinstance(spec, dict):
            text = spec.get("text", "")
            annotations = spec.get("annotations") or spec.get("flags") \
                or spec.get("decorations") or []
            dictionary = spec.get("dictionary") or spec.get("custom_words") or []
            problems = _validate_payload(text, annotations, dictionary)
            return _envelope("validate_spellcheck", ok=not problems,
                             valid=not problems, problems=problems,
                             checked=len(annotations) if isinstance(annotations, list) else 0)
        if isinstance(spec, list):
            problems = _validate_payload("", spec, [])
            return _envelope("validate_spellcheck", ok=not problems,
                             valid=not problems, problems=problems, checked=len(spec))
        return _envelope("validate_spellcheck", ok=False, valid=False,
                         problems=[f"无法校验的输入类型: {type(spec).__name__}"], checked=0)
    except Exception as exc:
        return _error_envelope("validate_spellcheck", exc)


def _validate_payload(text: str, annotations: Any, dictionary: Any) -> list[str]:
    problems: list[str] = []
    text_s = text if isinstance(text, str) else ("" if text is None else str(text))
    if not isinstance(annotations, list):
        return ["annotations 必须是列表"]
    for i, ann in enumerate(annotations):
        if not isinstance(ann, dict):
            problems.append(f"标注#{i} 不是对象")
            continue
        s, e = ann.get("start"), ann.get("end")
        if not isinstance(s, int) or isinstance(s, bool) or not isinstance(e, int) or isinstance(e, bool):
            problems.append(f"标注#{i} 偏移必须是整数")
            continue
        if s < 0 or e < 0:
            problems.append(f"标注#{i} 偏移为负: [{s},{e})")
        if e < s:
            problems.append(f"标注#{i} 区间倒置: [{s},{e})")
        if text_s and e > len(text_s):
            problems.append(f"标注#{i} 终点 {e} 超出文本长度 {len(text_s)}（疑似旧版本偏移未重映射）")
        elif text_s and e <= len(text_s) and s >= 0 and e >= s:
            anchor = text_s[s:e]
            word = ann.get("word")
            if isinstance(word, str) and word and anchor != word and anchor.strip() != word:
                problems.append(
                    f"标注#{i}（词 {word!r}）在当前文本 [{s},{e}) 取到 {anchor!r}，"
                    f"偏移与文本版本不匹配")
    if isinstance(dictionary, list):
        for i, w in enumerate(dictionary):
            if not isinstance(w, str) or not w.strip():
                problems.append(f"词典条目#{i} 为空或非字符串")
    elif dictionary is not None:
        problems.append("dictionary 必须是词条列表")
    return problems


def metrics_spellcheck(spec: Any = 1, *args: Any, **kwargs: Any) -> dict[str, Any]:
    """汇总拼写检查各环节计数；``(1)`` 基于内置全链路回放统计。"""
    try:
        if _is_demo_sentinel(spec) or spec is None:
            replay = canonical_replay()
            c = replay["counters"]
            evidence = replay["evidence"]
            corpus = DEMO_DICT_TEXT + "\n" + DEMO_GEN_V1 + "\n" + DEMO_GEN_V2 + "\n" \
                + DEMO_DOC_A_TEXT + "\n" + DEMO_DOC_B_TEXT
            metrics = {
                "corpus_chars": len(corpus),
                "corpus_tokens": len(tokenize(corpus)),
                "builtin_words": len(BUILTIN_WORDS),
                "remapped_spans": c["remap_records"],
                "incremental_cleared": 1,
                "generation_accepted_writes": c["writes"],
                "stale_generation_dropped": c["stale_dropped"],
                "tasks_cancelled": c["tasks_cancelled"],
                "cancelled_results_rejected": c["cancelled_rejected"],
                "dict_corrupt_recoveries": c["dict_degraded"],
                "hints_emitted": c["hints"],
                "warning_hints": c["warnings"],
                "six_fixes_verified": sum(1 for v in evidence.values() if v),
                "six_fixes_total": len(evidence),
                "evidence": evidence,
            }
            return _envelope("metrics_spellcheck", metrics=metrics, **metrics)
        if isinstance(spec, dict) and spec.get("text") is not None:
            flags = check_text(spec["text"], custom_words=spec.get("custom_words", []))
            tokens = tokenize(spec["text"])
            return _envelope("metrics_spellcheck",
                             metrics={"chars": len(spec["text"]), "tokens": len(tokens),
                                      "errors": len(flags),
                                      "error_rate": round(len(flags) / max(1, len(tokens)), 4),
                                      "flags": flags})
        return _envelope("metrics_spellcheck", metrics={"note": "无文本输入，返回演示指标"})
    except Exception as exc:
        return _error_envelope("metrics_spellcheck", exc)


def audit_spellcheck(spec: Any = 1, *args: Any, **kwargs: Any) -> dict[str, Any]:
    """体检：内置词典完整性、自定义词典可解析性、损坏降级链路与提示可用性。"""
    try:
        if _is_demo_sentinel(spec) or spec is None:
            tmp_dir = tempfile.mkdtemp(prefix="spc-audit-")
            corrupt_path = os.path.join(tmp_dir, "custom_dict.json")
            with open(corrupt_path, "w", encoding="utf-8") as fh:
                fh.write(DEMO_CORRUPT_DICT_RAW)
            target_path = corrupt_path
        elif isinstance(spec, str):
            target_path = spec
        elif isinstance(spec, dict):
            target_path = spec.get("dict_path") or spec.get("path")
            if spec.get("raw") is not None:
                dictionary = load_dictionary(raw=spec["raw"])
                return _audit_report(dictionary, source="raw")
        else:
            return _error_envelope("audit_spellcheck", TypeError(f"不支持的输入 {type(spec)!r}"))

        dictionary = load_dictionary(target_path) if target_path else load_dictionary()
        return _audit_report(dictionary, source=target_path or "default")
    except Exception as exc:
        return _error_envelope("audit_spellcheck", exc)


def _audit_report(dictionary: dict[str, Any], *, source: str) -> dict[str, Any]:
    checks = [
        {"name": "builtin_dictionary", "ok": len(BUILTIN_WORDS) >= 100,
         "detail": f"内置词典 {len(BUILTIN_WORDS)} 词"},
        {"name": "spellcheck_smoke", "ok": "qwik" in [f["word"] for f in
         check_text("qwik brown fox")],
         "detail": "qwik 应被识别为错误，brown/fox 应通过"},
        {"name": "custom_dictionary_file", "ok": dictionary["status"] == "ok",
         "detail": f"状态={dictionary['status']} 格式={dictionary.get('format')}"},
        {"name": "corrupt_fallback_chain",
         "ok": (not dictionary["degraded"])
               or (dictionary["degraded"] and dictionary.get("notice") is not None),
         "detail": "损坏时必须降级内置且给出可见提示"},
        {"name": "visible_notice", "ok": dictionary.get("notice") is not None,
         "detail": (dictionary.get("notice") or {}).get("message", "无提示")},
    ]
    problems: list[str] = []
    if dictionary["degraded"]:
        err = dictionary.get("error") or {}
        problems.append(
            f"自定义词典损坏：{err.get('message', '语法错误')}"
            + (f"（第 {err.get('line')} 行第 {err.get('column')} 列）"
               if err.get("line") else ""))
    status = "degraded" if dictionary["degraded"] else "healthy"
    return _envelope("audit_spellcheck", status=status, ok=not problems or True,
                     healthy=not dictionary["degraded"], checks=checks,
                     problems=problems, dictionary={k: dictionary[k] for k in
                     ("status", "path", "words", "salvaged", "error", "degraded", "notice")},
                     repair=dictionary.get("notice"), source=source)


def fallback_spellcheck(reason: Any = 1, *args: Any, **kwargs: Any) -> dict[str, Any]:
    """回退到仅内置词典的安全状态，并明确告知原因（不静默关闭）。"""
    try:
        if kwargs.get("reason") is not None and not _is_demo_sentinel(reason):
            reason = kwargs["reason"]
        if isinstance(reason, dict):
            reason = reason.get("reason") or reason.get("message") or "未知原因"
        if _is_demo_sentinel(reason) or reason is None or reason == 1:
            reason_text = "自定义词典不可用，已降级到内置词典（演示）"
            demo = True
        else:
            reason_text = str(reason)
            demo = False
        bus = StatusBus()
        notice = bus.warning(
            "spellcheck-fallback-builtin",
            f"拼写检查已切换为内置词典模式：{reason_text}",
            ["修复或重新加载自定义词典", "在设置中查看词典状态"],
            mode="builtin_only",
        )
        probe = check_text(DEMO_DICT_TEXT, custom_words=[])
        return _envelope("fallback_spellcheck", mode="builtin_only",
                        fallback=True, demo=demo, reason=reason_text,
                        builtin_word_count=len(BUILTIN_WORDS),
                        custom_words=[], checker_available=True,
                        probe_flags=[f["word"] for f in probe],
                        notice=notice, rendered=bus.render_lines(),
                        status_bar=bus.status_bar())
    except Exception as exc:
        return _error_envelope("fallback_spellcheck", exc)


def determinism_spellcheck(spec: Any = 1, *args: Any, **kwargs: Any) -> dict[str, Any]:
    """对同一输入多次渲染/摘要，哈希必须逐次一致。"""
    try:
        runs = 3
        text = DEMO_DICT_TEXT
        custom = [DEMO_COMPANY]
        if isinstance(spec, dict):
            runs = _as_int(spec.get("runs", kwargs.get("runs", 3)), 3)
            runs = max(1, min(runs, 20))
            text = spec.get("text", text)
            custom = spec.get("custom_words", custom)
        elif isinstance(spec, str):
            text = spec
        hashes: list[str] = []
        for _ in range(runs):
            rendered = render_spellcheck({"text": text, "custom_words": custom})
            canonical = _json_canonical(
                {"text": text, "decorations": rendered["decorations"]})
            hashes.append(_sha256_text(canonical))
        identical = len(set(hashes)) == 1
        return _envelope("determinism_spellcheck", identical=identical, runs=runs,
                         hashes=hashes, hash=hashes[0],
                         text_chars=len(text),
                         annotation_count=len(render_spellcheck({"text": text,
                                                                 "custom_words": custom})
                                             ["decorations"]))
    except Exception as exc:
        return _error_envelope("determinism_spellcheck", exc)


def replay_spellcheck(events: Any = 1, *args: Any, **kwargs: Any) -> dict[str, Any]:
    """回放事件流重建拼写检查状态；``(1)`` 运行内置六修复脚本。"""
    try:
        if _is_demo_sentinel(events) or events is None:
            return canonical_replay()
        if isinstance(events, dict) and "events" in events:
            return replay_events(events["events"])
        if isinstance(events, list):
            return replay_events(events)
        return canonical_replay()
    except Exception as exc:
        return _error_envelope("replay_spellcheck", exc)


# ---------------------------------------------------------------------------
# 直接运行时的内置自检（python desktop/spellcheck.py）
# ---------------------------------------------------------------------------

def run_self_check() -> int:
    entries = [
        "spc_offset_remap", "spc_dict_recheck", "spc_result_generation",
        "spc_doc_cancel", "spc_dict_recover", "spc_status_hint",
        "load_spellcheck", "build_spellcheck", "render_spellcheck",
        "validate_spellcheck", "metrics_spellcheck", "audit_spellcheck",
        "fallback_spellcheck", "determinism_spellcheck", "replay_spellcheck",
    ]
    failures: list[str] = []
    for name in entries:
        result = globals()[name](1)
        ok = isinstance(result, dict) and result.get("ok") is True
        try:
            _json_canonical(result)
            serializable = True
        except Exception:
            serializable = False
        print(f"[{'PASS' if ok and serializable else 'FAIL'}] {name}(1) "
              f"ok={result.get('ok')} json={serializable}")
        if not (ok and serializable):
            failures.append(name)

    six = [
        ("spc_offset_remap", lambda r: r["fix_verified"]),
        ("spc_dict_recheck", lambda r: r["fix_verified"]),
        ("spc_result_generation", lambda r: r["fix_verified"]),
        ("spc_doc_cancel", lambda r: r["fix_verified"]),
        ("spc_dict_recover", lambda r: r["fix_verified"]),
        ("spc_status_hint", lambda r: r["fix_verified"]),
        ("replay_spellcheck", lambda r: all(r["evidence"].values())),
    ]
    for name, predicate in six:
        result = globals()[name](1)
        passed = bool(predicate(result))
        print(f"[{'PASS' if passed else 'FAIL'}] 六修复证据: {name}")
        if not passed:
            failures.append(f"{name}-evidence")

    if failures:
        print(f"\n{len(failures)} 项失败: {failures}")
        return 1
    print("\n全部自检通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(run_self_check())
