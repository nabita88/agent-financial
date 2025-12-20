from __future__ import annotations
from typing import Dict


def _load_enhanced_company_master(extractor) -> Dict[str, Dict]:
    """
    향상된 회사 마스터 데이터 로드

    Single Source of Truth: stock_peer_groups 테이블
    - DB 연결 성공 시: stock_peer_groups에서 최신 종목 데이터 로드
    - DB 연결 실패 시: 빈 딕셔너리 반환 (stock_code = None 처리)

    Note: CSV 기반 fallback 제거됨 (단일 소스 원칙)
    """
    company_dict = {}

    # DB에서 company_master 로드 시도
    if hasattr(extractor, 'use_db') and extractor.use_db and extractor.db_conn:
        company_dict = _load_company_master_from_db(extractor)
        if company_dict:
            if getattr(extractor, "verbose", False):
                print(f"[OK] {len(company_dict)} companies loaded from stock_peer_groups (DB)")
            return company_dict
        if getattr(extractor, "verbose", False):
            print("[WARNING] DB에서 company_master 로드 실패")
    elif getattr(extractor, "verbose", False):
        print("[안내] DB 연결 없음 - company_master 비어있음 (stock_code = None)")

    # DB 없으면 빈 딕셔너리 반환 (CSV fallback 제거)
    return company_dict


def _load_company_master_from_db(extractor) -> Dict[str, Dict]:
    """
    stock_peer_groups 테이블에서 종목 마스터 로드 (최신 거래일 기준)

    Single Source of Truth: stock_peer_groups
    """
    company_dict = {}

    if not extractor.db_conn:
        return company_dict

    try:
        with extractor.db_conn.cursor() as cursor:
            # 종목 데이터 조회
            sql = """
                SELECT DISTINCT
                    stock_code,
                    stock_name,
                    market,
                    sector,
                    corp_code
                FROM stock_peer_groups
            """
            cursor.execute(sql)
            rows = cursor.fetchall()

            for row in rows:
                name = row.get('stock_name', '').strip()
                if name and len(name) >= 2:
                    company_dict[name] = {
                        "code": row.get('stock_code'),
                        "name": name,
                        "sector": row.get('sector'),
                        "market": row.get('market'),
                        "corp_code": row.get('corp_code'),
                        "length": len(name),
                        "type": "listed",
                        "verified": True
                    }

    except Exception as e:
        if getattr(extractor, "verbose", False):
            print(f"[ERROR] stock_peer_groups 로드 실패: {e}")

    return company_dict


# ═══════════════════════════════════════════════════════════════════════════
# DEPRECATED FUNCTIONS
# 아래 함수들은 stock_peer_groups Single Source of Truth 전환으로 더 이상 사용되지 않음
# 호환성을 위해 빈 딕셔너리를 반환하는 stub으로 유지
# ═══════════════════════════════════════════════════════════════════════════

def _get_comprehensive_additional_companies(extractor) -> Dict[str, Dict]:
    """
    DEPRECATED: comprehensive_companies.json은 더 이상 사용되지 않음
    Single Source of Truth: stock_peer_groups 테이블
    """
    return {}


def _get_fallback_additional_companies() -> Dict[str, Dict]:
    """
    DEPRECATED: CSV fallback 제거됨
    Single Source of Truth: stock_peer_groups 테이블
    """
    return {}


def _get_fallback_companies() -> Dict[str, Dict]:
    """
    DEPRECATED: CSV fallback 제거됨
    Single Source of Truth: stock_peer_groups 테이블
    """
    return {}
