"""읽을 범위 넓히기 확인 (GPU·DB 없이): uv run python test_reader.py"""
import json
import os
import tempfile
from pathlib import Path

tmp = tempfile.mkdtemp()
os.environ["DATABASE_URL"] = f"sqlite:///{tmp}/test.db"
os.environ["CHROMA_PATH"] = f"{tmp}/chroma"

from app import reader  # noqa: E402


def ch(cid, doc, n, **more):  # 글자 수 n짜리 청크. order_key가 seq를 쓰도록 fixture에서는 seq를 준다
    return {"chunk_id": cid, "doc_id": doc, "title": doc, "text": "가" * n, "seq": int(cid[1:]), **more}


def hit(c): return {"chunk": c, "score": 0.7}
def ids(reads): return [r["chunk"]["chunk_id"] for r in reads]


A = [ch("A0", "YGPA-001", 400), ch("A1", "YGPA-001", 500), ch("A2", "YGPA-001", 300)]
B = [ch("B0", "YGPA-002", 200), ch("B1", "YGPA-002", 200)]
L = [ch(f"L{i}", "LAW-001", 500, chunk_kind="article") for i in range(3, 8)]

# 1. 예산이 넉넉하면 문서 통째로, 문서 안은 원문 순서
assert ids(reader.expand([hit(A[1])], {"YGPA-001": A}, 12000)) == ["A0", "A1", "A2"]
# 2. 문서 순서는 근거가 처음 나온 순서
assert ids(reader.expand([hit(B[1]), hit(A[1])], {"YGPA-001": A, "YGPA-002": B}, 12000)) == ["B0", "B1", "A0", "A1", "A2"]
# 3. 통째로 안 들어가면 다음 → 이전 순으로, 안 들어가는 쪽은 멈춤 (500 + 300 = 800, 이전 400은 1000을 넘음)
assert ids(reader.expand([hit(A[1])], {"YGPA-001": A}, 1000)) == ["A1", "A2"]
# 4. 근거가 이미 예산을 넘으면 넓히지 않고 그대로
big = [ch(f"C{i}", f"YGPA-10{i}", 3000) for i in range(5)]
assert ids(reader.expand([hit(c) for c in big], {c["doc_id"]: [c, ch("C9", c["doc_id"], 100)] for c in big}, 12000)) == [f"C{i}" for i in range(5)]
# 5. 법령은 앞뒤 조문 하나씩만
assert ids(reader.expand([hit(L[2])], {"LAW-001": L}, 12000)) == ["L4", "L5", "L6"]
# 6. 법령이 아닌 문서를 먼저 넓힌다: 예산 1700 = 근거 1000 + A 나머지 700 → 법령 이웃 자리 없음
assert ids(reader.expand([hit(L[2]), hit(A[1])], {"LAW-001": L, "YGPA-001": A}, 1700)) == ["L5", "A0", "A1", "A2"]
# 7. 법령 서식은 넓히지 않는다. 더한 근거에는 added 표시
F = [ch("F0", "LAW-002", 300, chunk_kind="whole_form"), ch("F1", "LAW-002", 300, chunk_kind="article")]
assert ids(reader.expand([hit(F[0])], {"LAW-002": F}, 12000)) == ["F0"]
r = reader.expand([hit(A[1])], {"YGPA-001": A}, 12000)
assert [x.get("added", False) for x in r] == [True, False, True]
# 8. 같은 문서의 근거 둘, 문서 정보가 없는 경우
assert ids(reader.expand([hit(A[0]), hit(A[2])], {"YGPA-001": A}, 12000)) == ["A0", "A1", "A2"]
assert ids(reader.expand([hit(A[1])], {}, 12000)) == ["A1"]
# 9. 법령 이웃도 예산에 들어갈 때만: 근거 500 + 다음 조문 500 = 1000, 이전 조문은 안 들어감
assert ids(reader.expand([hit(L[2])], {"LAW-001": L}, 1000)) == ["L5", "L6"]
# 10. 예산을 넘기지 않는다 (적중 청크는 항상 포함)
for budget in (300, 700, 1200, 2500):
    got = reader.expand([hit(A[1]), hit(B[0])], {"YGPA-001": A, "YGPA-002": B}, budget)
    assert sum(min(len(x["chunk"]["text"]), 3000) for x in got) <= max(budget, 700), budget
    assert {"A1", "B0"} <= set(ids(got))
# 예산별로 고른 조각을 그대로 못 박는다: 다음 → 이전을 번갈아 (1000: 남은 300에 다음 A2만, 1200: A2 다음 B 통째)
assert ids(reader.expand([hit(A[1]), hit(B[0])], {"YGPA-001": A, "YGPA-002": B}, 1000)) == ["A1", "A2", "B0"]
assert ids(reader.expand([hit(A[1]), hit(B[0])], {"YGPA-001": A, "YGPA-002": B}, 1200)) == ["A1", "A2", "B0", "B1"]
D = [ch(f"D{i}", "YGPA-003", 100) for i in range(6)]
assert ids(reader.expand([hit(D[2])], {"YGPA-003": D}, 400)) == ["D1", "D2", "D3", "D4"]  # 다음 D3 → 이전 D1 → 다음 D4
# 11. 문서 안 순서값: 법령은 조문 키, 위치 값이 있으면 위치, 그 밖은 청크 ID를 만든 순번
law = lambda key, part=1: {"chunk_id": "x", "doc_id": "LAW-001", "source_locator": {"kind": "law_api", "article_key": key, "part": part}}
assert reader.order_key(law("0009001")) < reader.order_key(law("0010001")) < reader.order_key(law("0010002")) < reader.order_key(law("0010002", 2))
pos = lambda block, start: {"chunk_id": "x", "doc_id": "YGPA-030", "source_locator": {"kind": "attachment_composite", "source_refs": [{"block_index": block, "char_start": start}]}}
assert reader.order_key(pos(5, 0)) < reader.order_key(pos(5, 40)) < reader.order_key(pos(21, 0))
assert reader.order_key({"chunk_id": "z", "doc_id": "YGPA-001", "seq": 2}) < reader.order_key({"chunk_id": "a", "doc_id": "YGPA-001", "seq": 3})
# 법령 별표·서식 키(annex-…E, form-…F)와 모르는 모양도 오류 없이: 조문(번호순) → 별표 → 서식 → 그 밖
keys = ["form-000100F", "엉뚱한 키", "annex-000400E", "3", "annex-000100", "0002"]
got = [loc["source_locator"]["article_key"] for loc in sorted((law(k) for k in keys), key=reader.order_key)]
assert got == ["0002", "3", "annex-000100", "annex-000400E", "form-000100F", "엉뚱한 키"], got
assert reader.order_key(law("3", part="둘째")) and reader.order_key(law(None)) and reader.order_key(law(""))
# 표 행 조각은 글자 위치가 같다 → 행 번호로 순서를 정한다
row = lambda cid, r: {"chunk_id": cid, "doc_id": "YGPA-030", "source_locator": {"kind": "table_rows", "char_start": 120, "row_start": r}}
assert [c["chunk_id"] for c in sorted([row("z", 1), row("a", 7), row("m", 3)], key=reader.order_key)] == ["z", "m", "a"]
# 청크당 글자 상한은 prompt.CHUNK_CHARS·RAG_CHUNK_CHARS를 따른다 (따로 적은 값 없음)
assert not hasattr(reader, "LIMIT")
from unittest.mock import patch  # noqa: E402
import asyncio  # noqa: E402
from app import search  # noqa: E402
with patch.object(search, "doc_chunks", lambda docs, q="": {"YGPA-001": A}), patch.object(reader, "budget", lambda: 300):
    assert ids(asyncio.run(reader.read([hit(A[1])], "질문"))) == ["A1"]  # 기본 상한 3000: 근거 하나로 예산을 넘음
    with patch.dict(os.environ, {"RAG_CHUNK_CHARS": "100"}):
        assert ids(asyncio.run(reader.read([hit(A[1])], "질문"))) == ["A0", "A1", "A2"]  # 조각마다 100자로 셈
    assert ids(asyncio.run(reader.read([hit(A[1])], "질문", limit=100))) == ["A0", "A1", "A2"]


def no_db(docs, q=""):
    raise AssertionError("예산이 이미 찼으면 DB에 묻지 않는다")


# 근거가 이미 예산을 채웠으면 문서 조각을 가져오지 않는다 (결과는 넓히지 않은 근거 그대로, 문서 안 순서로)
with patch.object(search, "doc_chunks", no_db), patch.object(reader, "budget", lambda: 300):
    assert ids(asyncio.run(reader.read([hit(A[2]), hit(A[0])], "질문"))) == ["A0", "A2"]

# 12. 실제 색인이 있을 때만: 법령·홈페이지·게시판 문서에서 순서가 원문과 맞는지 (눈으로 확인한 문서)
index = Path(__file__).resolve().parents[2] / "data/index/bge-m3-dense-afcb8083efbe/chunks.jsonl"
if index.exists():
    rows = [json.loads(line) for line in index.read_text(encoding="utf-8").splitlines() if line.strip()]
    docs = {}
    for c in rows:
        if not c.get("parent_chunk_id"):
            docs.setdefault(c["doc_id"], []).append(c)
    # 모든 부모 청크에서 순서값을 오류 없이 만들고, 모든 문서에서 넓히기가 오류 없이 끝난다 (각 문서의 첫 청크를 근거로)
    for c in rows:
        if not c.get("parent_chunk_id"):
            reader.order_key(c)
    for doc, chunks in docs.items():
        got = reader.expand([hit(chunks[0])], {doc: chunks}, reader.READ_CHARS)
        assert chunks[0]["chunk_id"] in ids(got), doc
    # 법령: 조문 번호가 오름차순 (아래는 눈으로 확인한 문서. 색인에 없으면 건너뛴다)
    if "LAW-001" in docs:
        nums = [int(c["source_locator"]["article_key"]) for c in sorted(docs["LAW-001"], key=reader.order_key) if c.get("chunk_kind") == "article"]
        assert nums == sorted(nums) and len(nums) > 50
    # 첨부 규정: 조 번호가 오름차순 (제1조, 제2조, ...)
    import re
    if "YGPA-030" in docs:
        jo = [int(m.group(1)) for c in sorted(docs["YGPA-030"], key=reader.order_key) if (m := re.match(r"제(\d+)조", c["section_titles"][0]))]
        assert jo == sorted(jo) and jo[:2] == [1, 2]
    # 홈페이지·게시판 글: 청크 ID를 만든 순번이 1, 2, 3 ...으로 되살아나고, 본문이 이어지는 순서다
    if "MOF-3877" in docs:
        web = sorted(docs["MOF-3877"], key=reader.order_key)
        assert [reader.order_key(c)[1] for c in web] == [1, 2, 3]
    long_posts = [v for k, v in docs.items() if k.startswith("YGPA-B") and len(v) > 1]
    assert long_posts
    for v in long_posts[:20]:
        seqs = [reader.order_key(c)[1] for c in sorted(v, key=reader.order_key)]
        assert seqs == list(range(1, len(v) + 1)), seqs
print("ok")
