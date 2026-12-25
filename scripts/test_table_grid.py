"""scripts/25_collect_ygpa_org_hinterland.py의 표 → 글 변환 시험. 지어낸 표만 쓴다.

실행(저장소 루트): uv run --no-project python scripts/test_table_grid.py
"""
import importlib.util
from pathlib import Path

spec = importlib.util.spec_from_file_location("collect25", Path(__file__).with_name("25_collect_ygpa_org_hinterland.py"))
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)


def grid(table: str) -> list[str]:
    return m.html_text(table, grid=True).splitlines()


def old(table: str) -> list[str]:
    return m.html_text(table).splitlines()


TWO_ROW_HEAD = """<table><caption>지어낸 표</caption><thead>
<tr><th rowspan="2" colspan="2">조건</th><th colspan="2">요금</th></tr>
<tr><th>가 구역</th><th>나 구역</th></tr>
</thead><tbody>
<tr><td rowspan="2">기본요금</td><td>일반 업종</td><td>100원</td><td>300원<br>(시세×5/100)</td></tr>
<tr><td>지원 업종</td><td>150원</td><td></td></tr>
<tr><td>감면</td><td>대규모 투자</td><td colspan="2">3년간 50%</td></tr>
</tbody></table>"""

ROW_GROUP = """<table><thead><tr><th colspan="2">구분</th><th>가 구역</th><th>나 구역</th></tr></thead><tbody>
<tr><td rowspan="2">보증금</td><td>금액</td><td>면적 × 10원</td><td>면적 × 시세</td></tr>
<tr><td>납부시기</td><td colspan="2">계약일 이내</td></tr>
</tbody></table>"""

SIMPLE = """<table><thead><tr><th>절차</th><th>기한</th><th>비고</th></tr></thead><tbody>
<tr><td>모집</td><td>공고기간</td><td>기관</td></tr>
<tr><td>체결</td><td>안내일부터 90일 이내</td><td>기업 ↔ 기관</td></tr>
</tbody></table>"""

DITTO = """<table><thead><tr><th>절차</th><th>기한</th><th>비고</th></tr></thead><tbody>
<tr><td>모집</td><td>공고기간</td><td>기관</td></tr>
<tr><td>선정</td><td>〃</td><td>기관</td></tr>
</tbody></table>"""

NESTED = """<table><thead><tr><th colspan="2">부문</th><th>항목</th><th>배점</th></tr></thead><tbody>
<tr><td rowspan="2" colspan="2">능력(10)</td><td>구성</td><td>5</td></tr>
<tr><td>재무</td><td>5</td></tr>
<tr><td rowspan="3">계획(60)</td><td rowspan="2">총괄(25)</td><td>비전</td><td>3</td></tr>
<tr><td>전문성</td><td>3</td></tr>
<tr><td>유치(35)</td><td>규모</td><td>15</td></tr>
<tr><td colspan="2">합계</td><td></td><td>100</td></tr>
</tbody></table>"""

NO_HEAD = "<table><tr><td>이름</td><td>값</td></tr><tr><td>가</td><td>1</td></tr></table>"

RAGGED = "<table><tr><th>이름</th><th>값</th></tr><tr><td>가</td><td>1</td><td>덤</td></tr></table>"

REPEATED = """<table><thead><tr><th>조건</th><th>감면</th></tr></thead><tbody>
<tr><td>대규모 투자</td><td>3년간 50%</td></tr>
<tr><td>대규모 투자</td><td>3년간 50%</td></tr>
</tbody></table>"""

FULL_WIDTH = """<table><thead><tr><th>이름</th><th>값</th><th>비고</th></tr></thead><tbody>
<tr><td>가</td><td>1</td><td>없음</td></tr>
<tr><td colspan="3">※ 주의 문구</td></tr>
</tbody></table>"""


def test_two_row_head_keeps_column_names():
    assert grid(TWO_ROW_HEAD) == [
        "조건 | 요금(가 구역) | 요금(나 구역)",
        "기본요금 · 일반 업종 — 요금(가 구역): 100원; 요금(나 구역): 300원 (시세×5/100)",
        "기본요금 · 지원 업종 — 요금(가 구역): 150원; 요금(나 구역): (빈칸)",
        "감면 · 대규모 투자 — 요금(가 구역·나 구역 공통): 3년간 50%",
    ], grid(TWO_ROW_HEAD)


def test_row_group_is_repeated_on_every_row():
    assert grid(ROW_GROUP) == [
        "구분 | 가 구역 | 나 구역",
        "보증금 · 금액 — 가 구역: 면적 × 10원; 나 구역: 면적 × 시세",
        "보증금 · 납부시기 — 가 구역·나 구역 공통: 계약일 이내",
    ], grid(ROW_GROUP)


def test_table_without_merged_cells_is_unchanged():
    assert grid(SIMPLE) == old(SIMPLE) == [
        "절차 | 기한 | 비고",
        "모집 — 기한: 공고기간; 비고: 기관",
        "체결 — 기한: 안내일부터 90일 이내; 비고: 기업 ↔ 기관",
    ], grid(SIMPLE)


def test_ditto_mark_is_explained():
    assert grid(DITTO)[2] == "선정 — 기한: 〃(위와 같음); 비고: 기관", grid(DITTO)


def test_nested_row_groups():
    assert grid(NESTED) == [
        "부문 | 항목 | 배점",
        "능력(10) — 항목: 구성; 배점: 5",
        "능력(10) — 항목: 재무; 배점: 5",
        "계획(60) · 총괄(25) — 항목: 비전; 배점: 3",
        "계획(60) · 총괄(25) — 항목: 전문성; 배점: 3",
        "계획(60) · 유치(35) — 항목: 규모; 배점: 15",
        "합계 — 항목: (빈칸); 배점: 100",
    ], grid(NESTED)


def test_first_row_is_head_when_no_th():
    assert grid(NO_HEAD) == ["이름 | 값", "가 — 값: 1"], grid(NO_HEAD)


def test_ragged_table_falls_back_to_old_text():
    assert grid(RAGGED) == old(RAGGED) == ["이름 | 값", "가 | 1 | 덤"], grid(RAGGED)


def test_repeated_row_is_written_once():
    assert grid(REPEATED) == ["조건 | 감면", "대규모 투자 — 감면: 3년간 50%"], grid(REPEATED)


def test_full_width_cell_is_plain_text():
    assert grid(FULL_WIDTH) == ["이름 | 값 | 비고", "가 — 값: 1; 비고: 없음", "※ 주의 문구"], grid(FULL_WIDTH)


def test_default_text_is_the_same_as_before():
    """grid를 주지 않으면 예전 변환 그대로다 (이미 만든 청크와 글이 달라지지 않게)"""
    assert old(TWO_ROW_HEAD) == [
        "조건 | 요금",
        "가 구역 — 요금: 나 구역",
        "기본요금 | 일반 업종 | 100원 | 300원 (시세×5/100)",
        "지원 업종 | 150원 | -",
        "감면 | 대규모 투자 | 3년간 50%",
    ], old(TWO_ROW_HEAD)


if __name__ == "__main__":
    tests = [(k, v) for k, v in sorted(globals().items()) if k.startswith("test_")]
    for name, fn in tests:
        fn()
        print("ok", name)
    print(f"{len(tests)}개 통과")
