from __future__ import annotations

import pytest

from fr_core.embeddings.store import SEARCH_WIDTH, nearest_first


class _Session:
    def __init__(self) -> None:
        self.statements: list[str] = []

    def execute(self, statement) -> None:
        self.statements.append(str(statement))


@pytest.mark.unit
@pytest.mark.parametrize(("count", "width"), [(1, SEARCH_WIDTH), (100, SEARCH_WIDTH), (700, 700), (5000, 1000)])
def test_the_vector_index_searches_at_least_400_wide_and_at_most_1000(count: int, width: int) -> None:
    session = _Session()
    nearest_first(session, count)  # type: ignore[arg-type]
    assert session.statements == [f"SET LOCAL hnsw.ef_search = {width}", "SET LOCAL hnsw.iterative_scan = relaxed_order"]
    assert SEARCH_WIDTH == 400  # 98 of 100 people named right at 100, all at 400: loadtest/REPORT.md
