"""FS-06 结构化输出服务 —— 默认实现（schema 校验 + 错误反馈重试）。"""

from __future__ import annotations

from typing import Any, TypeVar, get_args, get_origin

from pydantic import BaseModel, TypeAdapter, ValidationError

from digital_person.core.fs.llm_gateway.llm_gateway_base import LLMGatewayBase, LLMMessage, parse_json
from digital_person.core.fs.structured_output.structured_output_base import StructuredOutputServiceBase

T = TypeVar("T", bound=BaseModel)


class StructuredOutputService(StructuredOutputServiceBase):
    """FS-06 主实现：schema 校验 + 一次带错误反馈的重试修复。"""

    def __init__(self, gateway: LLMGatewayBase) -> None:
        self.gateway = gateway

    async def generate(
        self,
        model_cls: type[T],
        prompt: str,
        *,
        system: str | None = None,
        model: str | None = None,
        temperature: float = 0.3,
        extra_context: list[LLMMessage] | None = None,
        strict: bool = True,
        max_retries: int = 1,
        describe_schema: bool = True,
        metadata: dict[str, Any] | None = None,
    ) -> T:
        """按 schema 生成并校验。

        strict=True：校验失败会带错误反馈重试（最多 max_retries 次），
                     仍失败则抛出异常。
        strict=False：重试后仍失败则宽松构造（填充默认值），保证流程不中断。

        describe_schema=True 时会把字段清单写进 prompt。
        **这是必需的**：OpenAI 兼容的 ``json_object`` 模式只要求「输出 JSON」，
        并不把 JSON Schema 传给模型；模型看不到字段定义就会漏填
        （典型症状：新增字段静默为空）。
        """
        schema = model_cls.model_json_schema()
        if describe_schema:
            prompt = f"{prompt}\n\n{self._schema_hint(schema)}"

        messages: list[LLMMessage] = list(extra_context or [])
        messages.append(LLMMessage(role="user", content=prompt))

        raw = await self.gateway.complete(
            messages,
            model=model,
            temperature=temperature,
            system=system,
            response_schema=schema,
            metadata=metadata,
        )
        error: Exception | None = None
        for attempt in range(max_retries + 1):
            try:
                data = parse_json(raw.text)
                return model_cls.model_validate(data)
            except (ValidationError, ValueError) as exc:
                error = exc
                if attempt == max_retries:
                    break
                # 一次修复重试：把错误反馈给模型
                messages.append(LLMMessage(role="assistant", content=raw.text))
                messages.append(
                    LLMMessage(
                        role="user",
                        content=(
                            f"输出不符合要求，错误：{exc}\n"
                            f"请严格按 schema 重新输出完整 JSON，不要省略任何字段。\n"
                            f"{self._schema_hint(schema)}"
                        ),
                    )
                )
                raw = await self.gateway.complete(
                    messages,
                    model=model,
                    temperature=0.1,
                    system=system,
                    response_schema=schema,
                    metadata=metadata,
                )

        if strict:
            # 把失败时的原始输出落盘，便于事后分析模型返回形状
            self._dump_failure(model_cls, raw.text, error)
            raise error or RuntimeError("结构化输出失败")
        # 宽松降级：跳过校验，保证流程不中断
        return self._lenient(model_cls, raw.text)

    @staticmethod
    def _dump_failure(model_cls: type[T], text: str, error: Exception | None) -> None:
        """把校验失败的原始输出写入临时目录（失败时不影响主流程）。"""
        import os
        import tempfile
        import time

        try:
            name = getattr(model_cls, "__name__", "model")
            path = os.path.join(
                tempfile.gettempdir(),
                f"dp_structured_failures_{name}_{int(time.time() * 1000)}.json",
            )
            with open(path, "w") as f:
                f.write(text or "")
        except Exception:  # noqa: BLE001
            pass

    @staticmethod
    def _lenient(model_cls: type[T], text: str) -> T:
        """宽松构造：逐字段尽力保留，坏字段丢弃而不是整份报废。

        真实踩过的坑：模型把 ``category`` 写成 ``"trait\"。"`` 这种带尾巴的值，
        一个字段非法就让整个列表字段被丢弃，整条蒸馏链路停摆。
        """
        try:
            data = parse_json(text)
        except Exception:  # noqa: BLE001
            data = {}
        if not isinstance(data, dict):
            data = {}
        try:
            return model_cls.model_validate(data)
        except Exception:  # noqa: BLE001
            return model_cls.model_construct(**_sanitize(model_cls, data))

    @staticmethod
    def _schema_hint(schema: dict[str, Any]) -> str:
        """把 JSON Schema 渲染成人类可读的字段清单。

        只给模型看字段名、类型、必填性与说明，
        不给完整 schema（噪声太大，且模型不需要 $defs 等元信息）。
        """
        lines = ["【输出 JSON 字段】（必须全部填写，不要省略）"]
        defs = schema.get("$defs") or schema.get("definitions") or {}

        def resolve(spec: dict[str, Any]) -> dict[str, Any]:
            """把 {"$ref": "#/$defs/X"} 展开成真正的字段定义。

            pydantic 把嵌套对象放进 ``$defs``，正文里只留一个引用。
            不展开的话，模型看到的就是「- items (array)」
            —— 根本不知道每项该有哪些字段，于是经常漏填 evidence。
            """
            ref = spec.get("$ref")
            if not ref:
                return spec
            name = str(ref).rsplit("/", 1)[-1]
            target = defs.get(name)
            if not isinstance(target, dict):
                return spec
            merged = {k: v for k, v in target.items() if k != "$defs"}
            for k, v in spec.items():
                if k != "$ref":
                    merged.setdefault(k, v)
            return merged

        def walk(spec: dict[str, Any], indent: str = "") -> None:
            spec = resolve(spec)
            props = spec.get("properties") or {}
            required = set(spec.get("required") or [])
            for name, sub in props.items():
                sub = resolve(sub)
                kind = sub.get("type", "any")
                desc = str(sub.get("description", "")).strip()
                mark = "" if name in required else "（可选）"
                head = f"{indent}- {name} ({kind}){mark}"
                if desc:
                    head += f"：{desc}"
                lines.append(head)
                if kind == "object" and sub.get("properties"):
                    walk(sub, indent + "  ")
                elif kind == "array":
                    item = resolve(sub.get("items") or {})
                    if item.get("type") == "object" and item.get("properties"):
                        lines.append(f"{indent}  每项为对象：")
                        walk(item, indent + "    ")
                    else:
                        ikind = item.get("type", "any")
                        idesc = str(item.get("description", "")).strip()
                        head2 = f"{indent}  每项为 {ikind}"
                        if idesc:
                            head2 += f"：{idesc}"
                        lines.append(head2)

        walk(schema)
        return "\n".join(lines)

    async def generate_dict(
        self, schema: dict[str, Any], prompt: str, **kwargs: Any
    ) -> dict[str, Any]:
        """不绑定 pydantic 类时的通用版本。"""
        messages = [LLMMessage(role="user", content=prompt)]
        raw = await self.gateway.complete(messages, response_schema=schema, **kwargs)
        return parse_json(raw.text)


def _sanitize(model_cls: type[BaseModel], data: dict[str, Any]) -> dict[str, Any]:
    """按 schema 逐字段清洗：能通过校验的保留，坏值丢弃。

    对「列表里某个元素非法」的情况，只丢掉那个元素，
    而不是丢掉整个列表。
    """
    out: dict[str, Any] = {}
    for name, field in model_cls.model_fields.items():
        if name not in data:
            continue
        value = data[name]
        annotation = field.annotation
        out[name] = _sanitize_value(annotation, value)
    return out


def _sanitize_value(annotation: Any, value: Any) -> Any:
    """清洗单个字段的值。"""
    origin = get_origin(annotation)

    # list[X]
    if origin is list:
        (inner,) = get_args(annotation) or (Any,)
        if not isinstance(value, list):
            return value
        kept = []
        for item in value:
            if isinstance(inner, type) and issubclass(inner, BaseModel):
                if isinstance(item, dict):
                    try:
                        kept.append(inner.model_validate(item))
                        continue
                    except Exception:  # noqa: BLE001
                        try:
                            kept.append(
                                inner.model_construct(**_sanitize(inner, item))
                            )
                            continue
                        except Exception:  # noqa: BLE001
                            continue
                elif isinstance(item, inner):
                    kept.append(item)
                continue
            kept.append(item)
        return kept

    # 嵌套 BaseModel
    if isinstance(annotation, type) and issubclass(annotation, BaseModel):
        if isinstance(value, dict):
            try:
                return annotation.model_validate(value)
            except Exception:  # noqa: BLE001
                return annotation.model_construct(**_sanitize(annotation, value))
        return value

    # 普通标量：能校验就校验，不能就原样保留
    try:
        return TypeAdapter(annotation).validate_python(value)
    except Exception:  # noqa: BLE001
        return value
