from __future__ import annotations
import re
from typing import Optional, List, Any


def safe_compile_pattern(alias: str) -> Optional[re.Pattern]:
    """정규식 패턴을 안전하게 컴파일"""
    try:
        return re.compile(re.escape(alias), re.IGNORECASE)
    except Exception as e:
        print(f"[WARNING] Pattern compilation failed: {alias} - {e}")
        return None


def safe_pattern_finditer(pattern: re.Pattern, text: str) -> List[re.Match]:
    """패턴 매칭을 안전하게 수행"""
    try:
        return list(pattern.finditer(text))
    except Exception as e:
        print(f"[WARNING] Pattern matching failed: {e}")
        return []


def safe_dict_get(dictionary: dict, key: str, default: Any = None) -> Any:
    """딕셔너리 조회를 안전하게 수행"""
    try:
        return dictionary.get(key, default)
    except Exception as e:
        print(f"[WARNING] Dictionary lookup failed: {key} - {e}")
        return default


def safe_json_load(file_path: str, strict: bool = False) -> Optional[dict]:
    """
    JSON 파일을 로드

    Args:
        file_path: JSON 파일 경로
        strict: True일 경우 파일 없거나 파싱 실패 시 예외 발생

    Returns:
        파싱된 딕셔너리 또는 None (strict=False일 때)

    Raises:
        FileNotFoundError: strict=True이고 파일이 없을 때
        json.JSONDecodeError: strict=True이고 JSON 파싱 실패 시
    """
    import json
    import os

    if not os.path.exists(file_path):
        if strict:
            raise FileNotFoundError(f"[FATAL] JSON 파일이 존재하지 않습니다: {file_path}")
        print(f"[WARNING] File not found: {file_path}")
        return None

    try:
        with open(file_path, 'r', encoding='utf-8') as f:
            return json.load(f)
    except json.JSONDecodeError as e:
        if strict:
            raise json.JSONDecodeError(
                f"[FATAL] JSON 파싱 실패: {file_path} - {e.msg}",
                e.doc, e.pos
            )
        print(f"[WARNING] JSON parsing failed: {file_path} - {e}")
        return None
    except Exception as e:
        if strict:
            raise ValueError(f"[FATAL] 파일 로드 실패: {file_path} - {e}") from e
        print(f"[WARNING] File load failed: {file_path} - {e}")
        return None


