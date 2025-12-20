"""Process-wide company-name resolver.

The alias dictionary is immutable for the lifetime of the application.  A
single resolver avoids repeatedly loading thousands of aliases for every
request while preserving the same public ``FinalCompanyExtractor`` API.
"""
from __future__ import annotations

from functools import lru_cache
from typing import Tuple

from database.connection import get_db_config
from lastsa.company_extractor import FinalCompanyExtractor


@lru_cache(maxsize=1)
def get_company_extractor() -> FinalCompanyExtractor:
    return FinalCompanyExtractor(db_config=get_db_config())


@lru_cache(maxsize=1)
def get_sorted_alias_items() -> Tuple[tuple[str, str], ...]:
    """Return immutable aliases sorted once, longest first.

    Query parsers are created per request, while the alias dictionary is static.
    Sorting thousands of aliases in every parser call was unnecessary and made
    large prompt regressions increasingly slow.
    """
    extractor = get_company_extractor()
    return tuple(
        sorted(
            extractor.alias_to_official.items(),
            key=lambda item: (-len(item[0]), item[0].casefold(), item[1]),
        )
    )
