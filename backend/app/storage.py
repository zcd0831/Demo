"""原子写文件：先写同目录临时文件，再整文件替换，避免读到写了一半的内容。"""

from __future__ import annotations

import os
import secrets
from pathlib import Path


def atomic_write(path: Path, data: bytes | str) -> None:
    """把 ``data``（字节或 UTF-8 文本）原子写入 ``path``，必要时创建父目录。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = path.with_name(f".{path.name}.{secrets.token_hex(4)}.tmp")
    try:
        if isinstance(data, str):
            temp_path.write_text(data, encoding="utf-8")
        else:
            temp_path.write_bytes(data)
        os.replace(temp_path, path)
    finally:
        temp_path.unlink(missing_ok=True)
