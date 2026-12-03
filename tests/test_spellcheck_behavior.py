"""拼写检查六项修复的行为测试（在 15 个契约用例之外补充真实断言）。

运行：python -m pytest -q

对应题目给出的六条修复要求：
偏移按文本版本重映射 / 词典按增量重检 / 结果按任务代次 /
任务按文档绑定 / 损坏按降级内置 / 状态按可见提示。
"""

import json

import pytest

import desktop.spellcheck as mod

ENTRIES = [
    "spc_offset_remap", "spc_dict_recheck", "spc_result_generation",
    "spc_doc_cancel", "spc_dict_recover", "spc_status_hint",
    "load_spellcheck", "build_spellcheck", "render_spellcheck",
    "validate_spellcheck", "metrics_spellcheck", "audit_spellcheck",
    "fallback_spellcheck", "determinism_spellcheck", "replay_spellcheck",
]


# ---------------------------------------------------------------------------
# 0. 契约健壮性：15 个入口 fn(1) 均为 ok dict、带 policy、可 JSON 序列化
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("name", ENTRIES)
def test_all_entries_demo_return_ok_dict_with_policy(name):
    result = getattr(mod, name)(1)
    assert isinstance(result, dict)
    assert result.get("ok") is True, result
    assert result.get("policy")
    json.dumps(result, ensure_ascii=False)


@pytest.mark.parametrize("name", ENTRIES)
def test_all_entries_tolerate_empty_none_and_garbage(name):
    fn = getattr(mod, name)
    calls = [lambda: fn(), lambda: fn(None), lambda: fn("garbage-text"),
             lambda: fn({"x": [None, 1, object()]}), lambda: fn([1, 2, 3])]
    for call in calls:
        result = call()
        assert isinstance(result, dict)
        json.dumps(result, ensure_ascii=False, default=str)


# ---------------------------------------------------------------------------
# 1. 偏移按文本版本重映射
# ---------------------------------------------------------------------------

def test_remap_span_prepend_insertion_moves_word_after_paragraph():
    # 旧文本 "qwik fox"，qwik 占 [0,4)；在开头插入 11 字符段落
    edit = {"start": 0, "end": 0, "insert": "note para\n\n"}
    assert mod.remap_span({"start": 0, "end": 4}, edit) == {"start": 11, "end": 15}
    new_text = mod.apply_edit_text("qwik fox", edit)
    assert new_text[11:15] == "qwik"          # 重映射后波浪线仍在原词上
    assert new_text[0:4] == "note"            # 旧偏移直接回填会落到插入段的 note


def test_remap_spans_along_edit_chain():
    spans = [{"start": 9, "end": 13}]
    edits = [{"start": 0, "end": 0, "insert": "ABCDE"},
             {"start": 0, "end": 0, "insert": "Z"}]
    assert mod.remap_spans(spans, edits) == [{"start": 15, "end": 19}]


def test_demo_offset_remap_legacy_vs_fixed():
    r = mod.spc_offset_remap(1)
    assert r["fix_verified"] is True
    legacy = r["legacy"]["decorations"][0]
    assert legacy["aligned"] is False
    assert legacy["anchor_text"] == "note"          # 旧偏移错位到别的词
    fixed = r["fixed"]["decorations"][0]
    assert fixed["aligned"] is True
    assert fixed["anchor_text"] == "qwik"
    assert (fixed["start"], fixed["end"]) == (11, 15)
    assert r["remap_table"][0]["shift"] == 11


def test_validate_payload_detects_stale_offsets():
    stale = mod._validate_payload(
        "note para\n\nqwik fox", [{"word": "qwik", "start": 0, "end": 4}], [])
    assert any("版本" in p or "不匹配" in p for p in stale)
    correct = mod._validate_payload(
        "note para\n\nqwik fox", [{"word": "qwik", "start": 11, "end": 15}], [])
    assert correct == []


def test_spc_offset_remap_rich_dict_api():
    r = mod.spc_offset_remap({
        "old_text": "qwik fox",
        "spans": [{"start": 0, "end": 4}],
        "edits": [{"start": 0, "end": 0, "insert": "note para\n\n"}],
    })
    assert r["ok"] is True and r["custom"] is True
    assert r["mapped"] == [{"start": 11, "end": 15}]
    assert r["new_text"][11:15] == "qwik"


# ---------------------------------------------------------------------------
# 2. 词典按增量重检
# ---------------------------------------------------------------------------

def test_demo_dict_recheck_clears_only_company():
    r = mod.spc_dict_recheck(1)
    assert r["fix_verified"] is True
    assert r["legacy"]["company_still_red"] is True
    assert r["legacy"]["cleared_count"] == 0
    fixed = r["fixed"]
    assert fixed["cleared_count"] == 1
    assert fixed["cleared"][0]["word"] == "ZhiheTech"
    assert fixed["remaining_words"] == ["qwik"]
    # 无关新词不触发任何重检
    assert r["unrelated_add"]["rechecked"] == 0
    assert r["unrelated_add"]["unchanged_words"] == ["ZhiheTech", "qwik"]
    # 初始偏移与语料一致
    assert r["company_span"] == {"start": 24, "end": 33}
    assert r["typo_span"] == {"start": 40, "end": 44}


def test_incremental_recheck_case_insensitive_match():
    flags = [{"word": "AcmeCorp", "start": 0, "end": 8}]
    report = mod.recheck_incremental(flags, ["acmecorp"], custom_words=[])
    assert report["rechecked"] == 1
    assert report["cleared_count"] == 1
    assert report["remaining"] == []


def test_spc_dict_recheck_rich_api():
    r = mod.spc_dict_recheck({"text": "ZhiheTech qwik", "added_words": ["ZhiheTech"]})
    assert r["ok"] is True
    assert r["report"]["cleared_count"] == 1
    assert [f["word"] for f in r["final_flags"]] == ["qwik"]


# ---------------------------------------------------------------------------
# 3. 结果按任务代次
# ---------------------------------------------------------------------------

def test_generation_gate_drops_old_generation():
    gate = mod.GenerationGate()
    assert gate.dispatch() == 1
    assert gate.dispatch() == 2
    assert gate.decide(2)["accepted"] is True
    stale = gate.decide(1)
    assert stale["accepted"] is False and stale["reason"] == "stale_generation"


def test_demo_result_generation_out_of_order():
    r = mod.spc_result_generation(1)
    assert r["fix_verified"] is True
    # 旧的 last-write-wins：新结果先到、旧结果后到，qwik 红标被盖回来
    assert r["legacy"]["stale_red_returned"] is True
    assert r["legacy"]["final_words"] == ["qwik"]
    # 代次门：同样的乱序，旧结果被丢弃，最终干净
    fixed = r["fixed"]
    assert fixed["clean"] is True
    assert [d["decision"] for d in fixed["decisions"]] == ["committed", "dropped"]
    assert fixed["accepted_generations"] == [2]
    assert len(fixed["dropped"]) == 1
    assert fixed["dropped"][0]["generation"] == 1


# ---------------------------------------------------------------------------
# 4. 任务按文档绑定 + 切换取消
# ---------------------------------------------------------------------------

def test_demo_doc_cancel_blocks_cross_document_write():
    r = mod.spc_doc_cancel(1)
    assert r["fix_verified"] is True
    legacy = r["legacy"]
    assert legacy["cross_doc_writes"] == 1
    assert legacy["contamination"][0]["word"] == "qwik"
    fx = r["fixed"]
    assert fx["cancelled_tasks"] == ["TA"]
    assert fx["late_doc_a_decision"]["applied"] is False
    assert fx["late_doc_a_decision"]["reason"] == "task_cancelled"
    assert fx["doc_b_own_decision"]["applied"] is True
    assert [f["word"] for f in fx["doc_b_annotations"]] == ["brwon"]
    assert fx["doc_a_annotations"] == []
    assert fx["no_cross_doc_write"] is True


def test_manager_result_writes_only_bound_document():
    manager = mod.DocumentManager()
    manager.open_doc("A", "qwik", activate=True)
    manager.open_doc("B", "the brown", activate=False)
    task = manager.start_check("A", task_id="X1")
    manager.switch_to("B")  # 切换：A 的在途任务被取消
    rejected = manager.deliver("X1", flags=[{"word": "qwik", "start": 0, "end": 4}])
    assert rejected["reason"] == "task_cancelled"
    assert manager.docs["B"]["annotations"] == []
    # 即使活动文档是 B，绑定到 A 的新任务结果也只写回 A
    manager.start_check("A", task_id="X2")
    applied = manager.deliver("X2", flags=[{"word": "qwik", "start": 0, "end": 4}])
    assert applied["applied"] is True and applied["doc_id"] == "A"
    assert [f["word"] for f in manager.docs["A"]["annotations"]] == ["qwik"]
    assert manager.docs["B"]["annotations"] == []


# ---------------------------------------------------------------------------
# 5. 损坏按降级内置
# ---------------------------------------------------------------------------

def test_demo_dict_recover_degrades_to_builtin_with_notice():
    r = mod.spc_dict_recover(1)
    assert r["fix_verified"] is True
    rec = r["recovery"]
    assert rec["degraded"] is True
    assert rec["mode"] == "builtin_fallback"
    assert r["parse_error"]["line"] == 5 and r["parse_error"]["column"] == 1
    assert "ZhiheTech" in r["salvaged_words"]
    assert "AcmeCorp" in r["salvaged_words"]
    assert r["visible_notice"]["level"] == "warning"
    assert r["visible_notice"]["actions"]
    # 降级后检查链路仍工作：公司名不在内置 → 仍被标红
    assert "ZhiheTech" in r["degraded_check_words"]
    # 完好词典路径：公司名被接受
    assert "ZhiheTech" not in r["healthy_check_words"]
    assert r["good_dict_words"] == ["ZhiheTech", "AcmeCorp"]


def test_load_dictionary_corrupt_and_valid_and_missing(tmp_path):
    corrupt = tmp_path / "custom_dict.json"
    corrupt.write_text(mod.DEMO_CORRUPT_DICT_RAW, encoding="utf-8")
    bad = mod.load_dictionary(corrupt)
    assert bad["status"] == "corrupt" and bad["degraded"] is True
    assert bad["words"] == []
    assert bad["error"]["line"] == 5
    assert bad["notice"]["actions"]

    good = tmp_path / "good.json"
    good.write_text(mod.DEMO_GOOD_DICT_RAW, encoding="utf-8")
    ok = mod.load_dictionary(good)
    assert ok["status"] == "ok"
    assert ok["words"] == ["ZhiheTech", "AcmeCorp"]

    missing = mod.load_dictionary(tmp_path / "does-not-exist.json")
    assert missing["status"] == "missing" and missing["degraded"] is False


def test_parse_corrupt_text_salvages_quoted_words():
    parsed = mod.parse_dictionary_text(mod.DEMO_CORRUPT_DICT_RAW)
    assert parsed["parse_ok"] is False
    assert parsed["error"]["type"] == "JSONDecodeError"
    assert parsed["salvaged"] == ["ZhiheTech", "AcmeCorp"]


# ---------------------------------------------------------------------------
# 6. 状态按可见提示
# ---------------------------------------------------------------------------

def test_demo_status_hint_visibility_matrix():
    r = mod.spc_status_hint(1)
    assert r["fix_verified"] is True
    for code, cell in r["visibility_matrix"].items():
        assert cell["emitted"] is True, code
        assert cell["rendered"] is True, code
    assert r["visibility_matrix"]["dict-corrupt-degraded"]["has_actions"] is True
    assert r["silent_failures"] == 0
    assert any("损坏" in line for line in r["rendered_lines"])


def test_status_bus_renders_all_levels_and_status_bar():
    bus = mod.StatusBus()
    bus.warning("dict-corrupt", "词典括号损坏，已降级内置", ["修复文件", "使用内置"])
    lines = bus.render_lines()
    assert "[警告]" in lines[0]
    assert "词典括号损坏" in lines[0] and "修复文件" in lines[0]
    assert bus.status_bar() == "词典括号损坏，已降级内置"
    snap = bus.snapshot()
    assert snap["warning_count"] == 1 and snap["error_count"] == 0


# ---------------------------------------------------------------------------
# 管线入口
# ---------------------------------------------------------------------------

def test_load_build_render_validate_pipeline():
    loaded = mod.load_spellcheck(1)
    assert loaded["ready"] is True
    assert loaded["builtin_words"] >= 100
    assert "ZhiheTech" in loaded["dictionary"]["words"]

    built = mod.build_spellcheck(1)
    assert built["ready"] is True and built["probe_ok"] is True
    assert {f["word"] for f in built["probe_flags"]} == {"qwik", "brwon"}

    rendered = mod.render_spellcheck(1)
    assert rendered["annotation_count"] == 1
    dec = rendered["decorations"][0]
    assert dec["word"] == "qwik" and (dec["start"], dec["end"]) == (40, 44)
    assert 'class="spc-error"' in rendered["html"]
    assert "wavy" in rendered["html"] and "qwik" in rendered["html"]

    validated = mod.validate_spellcheck(1)
    assert validated["ok"] is True and validated["problems"] == []


def test_metrics_audit_fallback_determinism():
    metrics = mod.metrics_spellcheck(1)
    assert metrics["six_fixes_verified"] == 6
    assert metrics["six_fixes_total"] == 6
    assert metrics["stale_generation_dropped"] >= 2

    audited = mod.audit_spellcheck(1)
    assert audited["status"] == "degraded"
    assert audited["problems"]
    assert audited["repair"]["actions"]

    fallback = mod.fallback_spellcheck(1)
    assert fallback["mode"] == "builtin_only"
    assert fallback["checker_available"] is True
    assert "ZhiheTech" in fallback["probe_flags"]
    assert "qwik" in fallback["probe_flags"]
    assert fallback["notice"]["level"] == "warning"

    det = mod.determinism_spellcheck(1)
    assert det["identical"] is True and det["runs"] == 3
    assert len(set(det["hashes"])) == 1


def test_determinism_custom_input():
    r = mod.determinism_spellcheck({"text": "qwik and brwon", "runs": 4})
    assert r["identical"] is True and r["runs"] == 4
    assert len(r["hash"]) == 64


# ---------------------------------------------------------------------------
# 端到端回放：六项修复在同一事件流中全部成立
# ---------------------------------------------------------------------------

def test_canonical_replay_evidence_and_state():
    r = mod.replay_spellcheck(1)
    assert r["ok"] is True and r["fix_verified"] is True
    assert all(r["evidence"].values()), r["evidence"]
    c = r["counters"]
    assert c["stale_dropped"] == 2
    assert c["tasks_cancelled"] == 1
    assert c["cancelled_rejected"] == 1
    assert c["dict_degraded"] == 1
    assert c["remap_records"] >= 2
    final = r["final_state"]
    assert final["active_doc"] == "doc-c"
    # doc-c 是切换后的新文档：从未收到 doc-b 被取消任务的结果
    assert final["docs"]["doc-c"]["annotations"] == []
    assert final["docs"]["doc-b"]["annotations"] == []
    # doc-a 最终由最新代次 T4 的干净结果覆盖
    assert final["docs"]["doc-a"]["annotations"] == []
    codes = {h["code"] for h in r["hints"]}
    assert {"dict-corrupt-degraded", "tasks-cancelled", "result-stale-dropped",
            "dict-incremental-recheck", "doc-switched"} <= codes
    json.dumps(r, ensure_ascii=False)


def test_replay_custom_event_list_and_dict_wrapper():
    events = [
        {"type": "open", "doc": "A", "text": "qwik fox"},
        {"type": "check", "doc": "A", "task": "T1"},
        {"type": "deliver", "task": "T1"},
    ]
    r1 = mod.replay_spellcheck(events)
    assert r1["ok"] is True
    ann = r1["final_state"]["docs"]["A"]["annotations"]
    assert len(ann) == 1 and ann[0]["word"] == "qwik"

    r2 = mod.replay_spellcheck({"events": events})
    assert r2["ok"] is True
    statuses = [rec["status"] for rec in r2["event_log"]]
    assert all(s in ("applied", "dispatched") for s in statuses)
    assert len(statuses) == 3


def test_replay_switch_cancel_and_late_result_is_isolated():
    events = [
        {"type": "open", "doc": "B", "text": "qwik fox", "activate": True},
        {"type": "check", "doc": "B", "task": "TB"},
        {"type": "open", "doc": "C", "text": "clean text", "activate": False},
        {"type": "switch", "to": "C"},
        {"type": "deliver", "task": "TB"},
        {"type": "check", "doc": "C", "task": "TC"},
        {"type": "deliver", "task": "TC"},
    ]
    r = mod.replay_spellcheck(events)
    assert r["counters"]["tasks_cancelled"] == 1
    assert r["counters"]["cancelled_rejected"] == 1
    assert r["final_state"]["docs"]["C"]["annotations"] == []
    assert r["final_state"]["docs"]["B"]["annotations"] == []
