"""BU-14 资料管理 —— 默认实现（上传 / 切块 / 关联）。

## 上传都做了什么

```
上传（文件 或 正文）
   │
   ├─ 文件 → 落盘副本（materials/<id>.<ext>）→ 解析正文
   │          ├─ .txt/.md/.csv → 按编码解码
   │          └─ .epub        → 解压取 spine 章节，去标签
   │
   ├─ 正文 → 入库 materials 表
   ├─ 关联人物 → material_characters
   └─ 切块 → material_chunks（带向量，可被 RAG 召回）
```

**EPUB 用标准库解析**（`zipfile` + `html.parser`），不引入第三方依赖——
打包产物因此不会变大。

**原文永远保留**：落盘一份原始文件副本，库里存正文全文。
前者是「这份资料是什么」，后者是「RAG 拿什么去检索」。
"""

from __future__ import annotations

import os
import re
import uuid
from html.parser import HTMLParser
from typing import Any

from digital_person.contracts.library import (
    MATERIAL_CATEGORIES,
    Material,
    MaterialChunk,
)
from digital_person.core.bu.material_library.material_library_base import (
    MaterialLibraryServiceBase,
)
from digital_person.core.fs.material_store.material_store_base import MaterialRepoBase

# 允许直接解析的纯文本扩展名
TEXT_SUFFIXES = {".txt", ".md", ".markdown", ".csv", ".json", ".text"}
# 需要特殊解析的电子书格式
EPUB_SUFFIX = ".epub"


class _HtmlTextExtractor(HTMLParser):
    """从 HTML/XHTML 中抽取纯文本（EPUB 正文）。"""

    SKIP = {"script", "style", "head", "title", "meta", "link"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in self.SKIP:
            self._skip_depth += 1
        elif tag in ("p", "div", "br", "li", "h1", "h2", "h3", "h4", "blockquote"):
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in self.SKIP and self._skip_depth > 0:
            self._skip_depth -= 1
        elif tag in ("p", "div", "li", "h1", "h2", "h3", "h4", "blockquote"):
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._skip_depth == 0:
            self.parts.append(data)

    def text(self) -> str:
        raw = "".join(self.parts)
        raw = re.sub(r"[ \t\r\f\v]+", " ", raw)
        raw = re.sub(r"\n\s*\n\s*\n+", "\n\n", raw)
        return raw.strip()


def extract_epub_text(data: bytes) -> str:
    """从 EPUB（zip）里抽取正文。

    流程：``META-INF/container.xml`` → OPF → spine 里的章节 → 去标签。
    任何一步失败都退化为「把 zip 里所有 html 都拼起来」，尽力而为。
    """
    import io
    import xml.etree.ElementTree as ET
    import zipfile

    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except Exception:  # noqa: BLE001
        return ""

    names = zf.namelist()

    def read(name: str) -> bytes:
        try:
            return zf.read(name)
        except KeyError:
            return b""

    opf_path = ""
    try:
        container = ET.fromstring(read("META-INF/container.xml"))
        for rootfile in container.iter():
            if rootfile.tag.endswith("rootfile"):
                opf_path = rootfile.get("full-path", "")
                if opf_path:
                    break
    except Exception:  # noqa: BLE001
        opf_path = ""

    chapter_files: list[str] = []
    if opf_path:
        try:
            opf = ET.fromstring(read(opf_path))
            base = os.path.dirname(opf_path)
            manifest: dict[str, str] = {}
            spine: list[str] = []
            for item in opf.iter():
                tag = item.tag.rsplit("}", 1)[-1]
                if tag == "item" and item.get("id") and item.get("href"):
                    manifest[item.get("id", "")] = item.get("href", "")
                elif tag == "itemref" and item.get("idref"):
                    spine.append(item.get("idref", ""))
            for idref in spine:
                href = manifest.get(idref)
                if not href:
                    continue
                full = os.path.normpath(os.path.join(base, href)).replace(os.sep, "/")
                if full in names:
                    chapter_files.append(full)
        except Exception:  # noqa: BLE001
            chapter_files = []

    if not chapter_files:
        chapter_files = [
            n for n in names if n.lower().endswith((".html", ".xhtml", ".htm"))
        ][:200]

    chunks: list[str] = []
    for name in chapter_files:
        raw = read(name)
        try:
            text = raw.decode("utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            continue
        parser = _HtmlTextExtractor()
        try:
            parser.feed(text)
        except Exception:  # noqa: BLE001
            continue
        body = parser.text()
        if body:
            chunks.append(body)
    return "\n\n".join(chunks)


def decode_text(data: bytes) -> str:
    """按常见编码尝试解码（UTF-8 → GBK → Latin-1）。"""
    for enc in ("utf-8", "utf-8-sig", "gb18030", "big5"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


class MaterialLibraryService(MaterialLibraryServiceBase):
    """BU-14 主实现。"""

    def __init__(
        self,
        store: MaterialRepoBase,
        storage_dir: str = "",
    ) -> None:
        self.store = store
        self.storage_dir = storage_dir

    # ── 上传 ───────────────────────────────────
    def upload(
        self,
        title: str,
        content: str = "",
        author: str | None = None,
        category: str = "book",
        nation: str | None = None,
        year: str | None = None,
        language: str | None = None,
        file_name: str | None = None,
        file_bytes: bytes | None = None,
        character_ids: list[str] | None = None,
        auto_chunk: bool = True,
    ) -> Material:
        if not title or not title.strip():
            raise ValueError("资料标题不能为空")

        text = content or ""
        file_path: str | None = None

        if file_bytes and not text:
            # 先解析再落盘：去重命中时就不必再写一份文件副本。
            text = self._parse_file(file_name or "", file_bytes)

        if not text.strip():
            raise ValueError("资料内容为空：需要正文或可解析的文件")

        # 去重：同一本书只能有一份。人物库「添加作品」与资料库「上传」
        # 是同一个动作的两个入口，必须落到同一份资料上。
        existing = self.store.find_material(title.strip(), author=author)
        if existing is not None:
            if text and len(text) > len(existing.content):
                # 正文更长了 → 换新的落盘副本，并删掉旧的那份。
                if file_bytes:
                    file_path = self._save_file(title, file_name, file_bytes)
                    self._remove_file(existing.file_path)
                existing = existing.model_copy(
                    update={
                        "content": text,
                        "word_count": len(text),
                        "updated_at": None,
                        "file_path": file_path or existing.file_path,
                        "file_name": file_name or existing.file_name,
                    }
                )
                existing = self.store.update_material(existing)
            if existing.origin != "library":
                # 用户主动上传过这份资料 → 它就是资料库的内容，
                # 往后删人物时不再连带删掉。
                existing = existing.model_copy(update={"origin": "library"})
                existing = self.store.update_material(existing)
            for cid in character_ids or []:
                self.store.link_character(existing.material_id, cid)
            if auto_chunk:
                count = self.rechunk(existing.material_id)
                existing = existing.model_copy(
                    update={"status": "chunked", "chunk_count": count}
                )
                self.store.update_material(existing)
            return existing

        material_id = f"mat_{uuid.uuid4().hex[:12]}"
        if file_bytes and not file_path:
            file_path = self._save_file(title, file_name, file_bytes)
        material = Material(
            material_id=material_id,
            title=title.strip(),
            author=author,
            category=category if category in MATERIAL_CATEGORIES else "book",
            nation=nation,
            year=year,
            language=language,
            word_count=len(text),
            file_name=file_name,
            file_path=file_path,
            content=text,
            status="uploaded",
            # 用户自己在资料库上传的资料。
            # 删人物时**不会**连带删掉它——
            # 它不属于任何人物，只是不再被那个人引用。
            origin="library",
        )
        saved = self.store.add_material(material)
        for cid in character_ids or []:
            self.store.link_character(material_id, cid)

        if auto_chunk:
            count = self.rechunk(material_id)
            saved = saved.model_copy(
                update={"status": "chunked", "chunk_count": count}
            )
            self.store.update_material(saved)
        return saved

    def _save_file(self, title: str, file_name: str | None, data: bytes) -> str:
        """把上传的原始文件落盘留档。"""
        if not self.storage_dir:
            return ""
        os.makedirs(self.storage_dir, exist_ok=True)
        suffix = os.path.splitext(file_name or "")[1].lower()
        safe = re.sub(r"[^\w一-鿿.-]+", "_", title.strip())[:60] or "material"
        path = os.path.join(self.storage_dir, f"{safe}_{uuid.uuid4().hex[:6]}{suffix}")
        with open(path, "wb") as fh:
            fh.write(data)
        return path

    def _parse_file(self, file_name: str, data: bytes) -> str:
        """按扩展名解析正文。"""
        suffix = os.path.splitext(file_name)[1].lower()
        if suffix == EPUB_SUFFIX:
            return extract_epub_text(data)
        if suffix in TEXT_SUFFIXES or not suffix:
            return decode_text(data)
        raise ValueError(
            f"暂不支持的文件格式：{suffix or '未知'}。"
            "请上传 .txt / .md / .epub，或直接粘贴正文。"
        )

    # ── 读取 ───────────────────────────────────
    def list_materials(
        self, character_id: str | None = None, category: str | None = None
    ) -> list[Material]:
        return self.store.list_materials(character_id=character_id, category=category)

    def get_material(self, material_id: str) -> Material | None:
        return self.store.get_material(material_id)

    def list_chunks(self, material_id: str) -> list[MaterialChunk]:
        return self.store.list_chunks(material_id)

    # ── 关联 ───────────────────────────────────
    def link_character(self, material_id: str, character_id: str) -> Material:
        # 先确认资料存在：不然后面会撞外键约束，报成 500
        if self.store.get_material(material_id) is None:
            raise KeyError(f"资料不存在: {material_id}")
        self.store.link_character(material_id, character_id)
        material = self.store.get_material(material_id)
        if material is None:
            raise KeyError(f"资料不存在: {material_id}")
        return material

    def unlink_character(self, material_id: str, character_id: str) -> Material:
        if self.store.get_material(material_id) is None:
            raise KeyError(f"资料不存在: {material_id}")
        self.store.unlink_character(material_id, character_id)
        material = self.store.get_material(material_id)
        if material is None:
            raise KeyError(f"资料不存在: {material_id}")
        return material

    # ── 删除 ───────────────────────────────────
    def delete_material(self, material_id: str) -> bool:
        material = self.store.get_material(material_id)
        ok = self.store.delete_material(material_id)
        if ok and material is not None and material.file_path:
            # 落盘副本也要清掉，否则磁盘上会留下孤儿
            self._remove_file(material.file_path)
        return ok

    def _remove_file(self, path: str | None) -> None:
        """删掉落盘副本（不存在就当没事）。"""
        if not path:
            return
        try:
            if os.path.exists(path):
                os.remove(path)
        except OSError:
            pass

    # ── 切块 ───────────────────────────────────
    def chunk_text(self, text: str, size: int = 480, overlap: int = 80) -> list[str]:
        """把正文切成检索单元。

        先按段落（空行/换行）切，再把短段落聚合到目标长度，
        相邻块之间保留一段重叠，避免答案正好落在块的接缝上。
        """
        if not text or not text.strip():
            return []
        paragraphs = [
            p.strip() for p in re.split(r"\n\s*\n|\r\n\s*\r\n", text) if p.strip()
        ]
        if not paragraphs:
            paragraphs = [text.strip()]

        chunks: list[str] = []
        buf = ""
        for para in paragraphs:
            if len(para) > size:
                if buf:
                    chunks.append(buf)
                    buf = ""
                for i in range(0, len(para), size - overlap):
                    chunks.append(para[i : i + size])
                continue
            if not buf:
                buf = para
            elif len(buf) + len(para) + 1 <= size:
                buf = f"{buf}\n{para}"
            else:
                chunks.append(buf)
                tail = buf[-overlap:] if overlap > 0 else ""
                buf = f"{tail}\n{para}" if tail else para
        if buf.strip():
            chunks.append(buf.strip())
        return [c for c in chunks if c.strip()]

    def rechunk(self, material_id: str) -> int:
        material = self.store.get_material(material_id)
        if material is None:
            raise KeyError(f"资料不存在: {material_id}")
        chunks = self.chunk_text(material.content)
        return self.store.replace_chunks(material_id, chunks)
