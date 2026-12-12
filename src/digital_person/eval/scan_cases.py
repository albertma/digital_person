"""深度扫描的评测集 —— 人工标注的「金标准」。

## 为什么需要它

深度扫描是一个**长链路**：切场景 → 出场索引 → 事件账本 → 分维度归纳。
每一环都可能悄悄坏掉，而坏掉的表现往往是「看起来还挺像回事」：

- 出场索引漏了 30% 的章节 → 归纳出来的要素少一半，但读起来没毛病；
- 事件账本把别人的台词算成主角的 → 要素里的「表达习惯」全是别人的习惯；
- 归纳时把单次行为当成稳定特质 → 人物画像看着丰富，其实全是噪声。

**光看输出没法判断对错**，必须有标注集 + 指标下限。

## 标注格式

每个用例是一个 JSON 文件：

```json
{
  "name": "用例名",
  "material": "正文",
  "character": {
    "name": "人物名",
    "aliases": ["别名"]
  },
  "expect": {
    "scenes_min": 1,
    "chapters_covered": 3,
    "chapters_total": 3,
    "events_min": 5,
    "attribution_min": 0.0,
    "dimensions": ["trait", "speech_habit"],
    "must_include": ["必须出现的要素关键词"]
  }
}
```

## 指标下限

见 `evaluation.py` —— 指标低于下限则测试失败。
下限是**回归护栏**：改了代码之后指标掉了，要能立刻发现。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

EVAL_DIR = Path(__file__).parent / "cases"


def load_cases() -> list[dict[str, Any]]:
    """读取全部评测用例。"""
    out: list[dict[str, Any]] = []
    if not EVAL_DIR.exists():
        return out
    for path in sorted(EVAL_DIR.glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        data["_path"] = str(path)
        out.append(data)
    return out


def case_names() -> list[str]:
    return [c["name"] for c in load_cases()]
