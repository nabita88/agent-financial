from __future__ import annotations
from collections import defaultdict
from typing import Dict, List, Set, Optional
import re
from . import utils, error_handler


def _is_ascii_alias(alias: str) -> bool:
    """Return True when an alias consists only of ASCII word/punctuation chars."""
    return bool(alias) and all(ord(ch) < 128 for ch in alias)


def find_alias_occurrences(alias: str, text: str) -> List[tuple[int, int]]:
    """Return all alias spans using the project's boundary policy.

    The previous comparison parser called :func:`re.finditer` separately for
    every one of the roughly 3,600 aliases on every request.  Besides repeatedly
    compiling expressions, that path did not apply the ASCII-token boundary
    rule used by :func:`alias_occurs_in_text`.  A deterministic ``str.find``
    scan is both faster and consistent with single-company resolution.
    """
    alias = (alias or "").strip()
    text = text or ""
    if not alias or not text:
        return []

    if _is_ascii_alias(alias):
        needle = alias.casefold()
        haystack = text.casefold()
    else:
        needle = alias
        haystack = text

    spans: List[tuple[int, int]] = []
    start = 0
    while True:
        index = haystack.find(needle, start)
        if index < 0:
            break
        end = index + len(needle)

        if _is_ascii_alias(alias):
            left = haystack[index - 1] if index > 0 else ""
            right = haystack[end] if end < len(haystack) else ""
            left_is_ascii_word = bool(left) and left.isascii() and left.isalnum()
            right_is_ascii_word = bool(right) and right.isascii() and right.isalnum()
            if left_is_ascii_word or right_is_ascii_word:
                start = index + 1
                continue

        spans.append((index, end))
        start = end if end > index else index + 1

    return spans


def alias_occurs_in_text(alias: str, text: str) -> bool:
    """Check an alias without matching short ASCII aliases inside longer tokens."""
    return bool(find_alias_occurrences(alias, text))


def replace_alias_in_text(text: str, alias: str, replacement: str) -> str:
    """Replace alias occurrences using the same boundary policy as matching."""
    alias = (alias or "").strip()
    if not alias or not text:
        return text
    if _is_ascii_alias(alias):
        pattern = rf"(?<![A-Za-z0-9]){re.escape(alias)}(?![A-Za-z0-9])"
        return re.sub(pattern, replacement, text, flags=re.IGNORECASE)
    return text.replace(alias, replacement)


def _is_preferred_share_name(name: str) -> bool:
    """Return True for Korean preferred-share suffixes such as 우/1우/2우B."""
    import re
    return bool(re.search(r"(?:\d*우B?|우)$", name or ""))


def _register_alias(extractor, alias: str, official_name: str) -> None:
    """Register an alias without letting preferred shares steal common aliases."""
    existing = extractor.alias_to_official.get(alias)
    if existing and existing != official_name:
        alias_is_explicit_preferred = _is_preferred_share_name(alias)
        existing_is_preferred = _is_preferred_share_name(existing)
        incoming_is_preferred = _is_preferred_share_name(official_name)

        if incoming_is_preferred and not existing_is_preferred and not alias_is_explicit_preferred:
            return
        if existing_is_preferred and not incoming_is_preferred:
            extractor.alias_to_official[alias] = official_name
            return
        # For any other ambiguous alias, preserve the first deterministic owner.
        return
    extractor.alias_to_official[alias] = official_name


def _merge_krx_aliases(extractor, path: str) -> None:
    """
    normalized_aliases.json에서 별칭 데이터 병합

    SSOT: lastsa/sysm/normalized_aliases.json
    - 이 경로만 사용하며, 다른 경로는 참조하지 않음
    - 파일이 없거나 JSON 파싱 실패 시 예외 발생 (strict=True)

    Note: stock_code는 힌트로 추출, 최종 확정은 stock_peer_groups DB 기준
    """
    # strict=True: 파일 없거나 파싱 실패 시 예외 발생
    krx_data = error_handler.safe_json_load(path, strict=True)
    if not krx_data:
        raise ValueError(f"[FATAL] 별칭 데이터가 비어있습니다: {path}")

    for official_name, aliases_list in krx_data.items():
        if not isinstance(aliases_list, list) or len(aliases_list) == 0:
            continue

        ticker, aliases = _parse_krx_aliases(aliases_list, extractor)

        _register_company(extractor, official_name, ticker, aliases)


def _parse_krx_aliases(
    aliases_list: List[str],
    extractor=None
) -> tuple[Optional[str], List[str]]:
    """
    별칭 리스트에서 종목코드와 별칭 분리

    Args:
        aliases_list: 별칭 리스트 (예: ["005930", "삼성", "Samsung"])
        extractor: FinalCompanyExtractor 인스턴스 (DB 검증용, 선택적)

    Returns:
        (ticker, aliases) 튜플

    Note:
        - 6자리 숫자는 "후보 stock_code"로 추출
        - extractor가 제공되면 DB에서 검증 시도
        - DB 검증 실패해도 힌트로 사용 (최종 확정은 _enrich_with_codes에서)
    """
    ticker = None
    aliases = []

    for item in aliases_list:
        if item.isdigit() and len(item) == 6:
            # 6자리 숫자 → 후보 stock_code
            candidate_ticker = item

            # DB 검증 가능하면 검증
            if extractor and hasattr(extractor, '_verify_stock_code_exists'):
                if extractor._verify_stock_code_exists(candidate_ticker):
                    ticker = candidate_ticker  # DB에서 확인됨
                else:
                    # DB에 없어도 힌트로 사용 (normalized_aliases.json 데이터 신뢰)
                    ticker = candidate_ticker
            else:
                # DB 없으면 그대로 힌트로 사용
                ticker = candidate_ticker
        else:
            # 나머지 → 별칭
            aliases.append(item)

    return ticker, aliases


def _register_company(extractor, official_name: str, ticker: Optional[str], aliases: List[str]) -> None:



    if official_name not in extractor.company_master:
        extractor.company_master[official_name] = {
            "code": ticker,  # "005930"
            "name": official_name,  # "삼성전자"
            "market": "KRX",
            "length": len(official_name),
            "type": "listed",
            "verified": True
        }



    existing_aliases: Set[str] = set(extractor.company_aliases.get(official_name, []))


    existing_aliases.update(aliases)


    existing_aliases.add(official_name)

    extractor.company_aliases[official_name] = list(existing_aliases)


    for alias in aliases:
        _register_alias(extractor, alias, official_name)


def _build_enhanced_company_aliases(extractor) -> Dict[str, List[str]]:

    aliases = extractor.company_aliases if hasattr(extractor, 'company_aliases') else defaultdict(list)

    suffix_rules = {
        "전자": _create_electronics_aliases,  # "삼성전자" → ["삼성"]
        "자동차": _create_automotive_aliases,  # "현대자동차" → ["현대", "현대차"]
        "홀딩스": _create_holding_aliases,  # "삼성홀딩스" → ["삼성"]
    }


    for company_name in extractor.company_master.keys():



        if company_name not in aliases:
            aliases[company_name] = []
        if company_name not in aliases[company_name]:
            aliases[company_name].append(company_name)



        for suffix, rule_func in suffix_rules.items():
            if suffix in company_name:

                new_aliases = rule_func(company_name, suffix)


                _add_aliases(extractor, company_name, aliases, new_aliases)



    for company in aliases:
        aliases[company] = list(set(aliases[company]))

    if getattr(extractor, "verbose", False):
        print(f"[OK] Total {len(extractor.alias_to_official)} alias mappings built")

    return dict(aliases)


def _create_electronics_aliases(company_name: str, suffix: str) -> List[str]:

    base = company_name.replace(suffix, "")
    return [base] if len(base) > 1 else []


def _create_automotive_aliases(company_name: str, suffix: str) -> List[str]:

    base = company_name.replace(suffix, "")
    if len(base) <= 1:
        return []

    aliases = [base]  # ["현대"]
    base_with_cha = base + "차"  # "현대차"
    aliases.append(base_with_cha)  # ["현대", "현대차"]
    return aliases


def _create_holding_aliases(company_name: str, suffix: str) -> List[str]:

    base = company_name.replace(suffix, "")
    return [base] if len(base) > 1 else []


def _add_aliases(extractor, official_name: str, aliases_dict: Dict, new_aliases: List[str]) -> None:

    for alias in new_aliases:
        if alias not in aliases_dict[official_name]:
            # aliases_dict에 별칭 추가
            aliases_dict[official_name].append(alias)
            # aliases_dict["삼성전자"] = ["삼성전자", "삼성"]

            # 역매핑 저장
            _register_alias(extractor, alias, official_name)
            # alias_to_official["삼성"] = "삼성전자"


def _normalize_to_official_name(extractor, company: str) -> str:
    """
    회사명을 공식 명칭으로 정규화
    
    예시:
        extractor._normalize_to_official_name("삼성")  # "삼성전자"
        extractor._normalize_to_official_name("현대차")  # "현대자동차"
        extractor._normalize_to_official_name("SK하이닉스")  # "SK하이닉스" (이미 공식명)
        extractor._normalize_to_official_name("알수없는회사")  # "알수없는회사" (변환 실패 시 원본 반환)
    """

    # 1순위: alias_to_official에서 찾기
    if company in extractor.alias_to_official:
        return extractor.alias_to_official[company]
        # "삼성" → "삼성전자" 변환


    if company in extractor.company_master:
        return company
        # "삼성전자" → "삼성전자" (그대로)


    for official in extractor.company_master.keys():
        similarity = utils._calculate_string_similarity(company, official)
        if similarity > 0.9:
            return official



    return company


def _find_similar_companies(extractor, company: str, threshold: float = 0.8) -> List[str]:

    similar = []

    for master_company in extractor.company_master.keys():
        similarity = utils._calculate_string_similarity(company, master_company)
        if similarity >= threshold:
            similar.append(master_company)

    return similar[:3]
