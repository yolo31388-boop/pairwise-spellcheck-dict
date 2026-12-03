# pairwise-spellcheck-dict

## 领域

应用开发

## 主题

拼写检查与自定义词典

## 说明

偏移按文本版本重映射、结果按任务代次、任务按文档绑定。

## 目录

- `desktop/__init__.py`
- `desktop/spellcheck.py`：15 个入口全部实现（6 个修复入口 + 9 个管线入口），纯标准库
- `tests/test_spellcheck.py`：15 个参数化契约用例（`fn(1)` 非 None）
- `tests/test_spellcheck_behavior.py`：六项修复的 53 个行为断言
- `conftest.py`：把仓库根目录加入 `sys.path`

## 运行

```bash
python -m pytest -q
# 仅运行题目自带契约测试：
python -m pytest tests/test_spellcheck.py -q
# 模块内置自检（15 入口 + 六项证据）：
python -I desktop/spellcheck.py
# 独立行为自检（仓库外，不依赖 pytest）：
python3 -I /home/zhangfeng/feedback/spellcheck_selfcheck/behavior_check.py
```

初始状态：15 个用例全部失败；实现后 `python -m pytest -q` 为 **68 passed**。

## 六个故障 → 修复映射（`desktop/spellcheck.py`）

| 题目故障 | 修复原则 | 入口 / 核心实现 | 可观察证据（`fn(1)` 演示） |
|---|---|---|---|
| 改动后按旧字符偏移回填，插入段落后波浪线整体错位到别的词 | 偏移按文本版本重映射 | `spc_offset_remap` / `remap_span`、`remap_spans`、`remap_annotations`：编辑 `[start,end)→insert` 沿编辑链映射区间两端（含插入点边界） | 旧偏移 `[0,4)` 在新文本落到插入段的 `note`；重映射后 `[11,15)` 仍锚定 `qwik` |
| 公司名加入自定义词典后，已标红词不重检、仍显示错误 | 词典按增量重检 | `spc_dict_recheck` / `recheck_incremental`：只重判与新增词形匹配的旧标红，其余保留 | 加 `ZhiheTech` 后恰好清除该词 1 处，`qwik` 保留；无关新词重检数为 0 |
| 连续输入多任务并发，后发先回、旧结果覆盖正确标注 | 结果按任务代次 | `spc_result_generation` / `GenerationGate`、`commit_by_generation`：仅最新代次可提交 | 乱序 g2→g1：无门控时旧 `qwik` 红标盖回；门控后 g1 被 `stale_generation` 丢弃、最终无标注 |
| 切换文档时上一文档检查仍在跑，结果写进新文档正文 | 任务按文档绑定 | `spc_doc_cancel` / `DocumentManager`：任务强绑 `doc_id`，结果只写回所属文档；`switch_to` 取消旧文档在途任务 | 旧共享槽把 doc-a 的 `qwik` 写进 doc-b；修复后 TA 被 `task_cancelled` 拒绝，doc-b 只剩自己的 `brwon` |
| 词典文件被外部改坏一个括号，加载失败、拼写检查静默关闭 | 损坏按降级内置 | `spc_dict_recover` / `parse_dictionary_text`、`load_dictionary`、`recover_dictionary`：JSON 容错 + 行列定位 + 引号词条抢救，硬损坏降级内置 | 坏括号文件报第 5 行第 1 列；抢救出 2 词条但不激活；`mode=builtin_fallback`，检查链路仍抓出 `ZhiheTech/qwik` |
| 上述状态没有任何可见提示 | 状态按可见提示 | `spc_status_hint` / `StatusBus`：级别+代码+文案+操作建议，可渲染状态栏/Toast | 提示矩阵 6 类状态全部发出且可渲染；损坏警告带 3 条操作；`silent_failures=0` |

## 管线入口

- `load_spellcheck`：内置词典（373 词）始终可用；自定义词典路径/文本/内联三入口加载，损坏走恢复链路。
- `build_spellcheck`：确定性引擎配置快照（分词器、大小写不敏感、建议距离 ≤2、代次/绑定策略）+ 探针自检。
- `render_spellcheck`：输出带字符偏移的 `decorations` 与红色波浪线 HTML（先转义再切片）。
- `validate_spellcheck`：校验偏移整数/边界/区间合法/锚点与当前文本一致（能抓出旧版本偏移未重映射）、词典条目非空。
- `metrics_spellcheck`：汇总重映射、增量清除、代次丢弃、取消/拒绝、降级、提示计数与六项修复完成度。
- `audit_spellcheck`：体检内置词典、检查冒烟、自定义文件可解析性、降级链与可见提示。
- `fallback_spellcheck`：返回仅内置词典的安全状态与原因警告，检查能力不关闭。
- `determinism_spellcheck`：同一输入多次渲染的规范化 SHA-256 摘要逐次一致。
- `replay_spellcheck`：事件流回放（open/edit/append/fix_word/dict_add/dict_corrupt/check/deliver/switch/hint），内置脚本串联全部六项修复并给出逐项证据；也接受自定义事件列表。

所有 15 个入口对无参 / `None` / 任意垃圾输入都返回可 JSON 序列化的 dict，不向调用方抛异常。
