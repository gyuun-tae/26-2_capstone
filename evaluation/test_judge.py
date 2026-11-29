"""judge_pack.py · judge_tally.py 시험 — 지어낸 답변 3줄 × 구성 2개만 쓴다(실제 FAQ 없음). 파일은 모두 임시 폴더에 만든다.
실행(저장소 루트에서): cd src/api && PYTHONIOENCODING=utf-8 uv run --with openpyxl python ../../evaluation/test_judge.py
"""
import json
import os
from pathlib import Path
import sys
import tempfile

from openpyxl import load_workbook

sys.path.insert(0, str(Path(__file__).resolve().parent))
import judge_pack as jp  # noqa: E402
import judge_tally as jt  # noqa: E402

tmp = Path(tempfile.mkdtemp())


def write_jsonl(path: Path, rows):
    path.write_text("\n".join(json.dumps(x, ensure_ascii=False) for x in rows), encoding="utf-8")


def row(i, answer_type, answer, sources, total, first, trace=None):
    r = {"id": f"Q{i}", "faq_no": i, "question": f"가짜 질문 {i}", "answer_type": answer_type, "error": None,
         "answer": answer, "source_chunks": sources, "searched_chunks": sources,
         "first_token_s": first, "total_s": total, "timings": {}}
    if trace is not None:
        r["trace"] = trace
    return r


# 가짜 색인: 설명 줄(META_LINE)이 하나 섞여 있다
index = tmp / "index"
index.mkdir()
write_jsonl(index / "chunks.jsonl", [
    {"chunk_id": "C1", "title": "가짜 제목 1", "text": "첫째 줄\n표 YGPA-001-T001 (가짜)\n둘째 줄"},
    {"chunk_id": "C2", "title": "가짜 제목 2", "text": "가" * 50},
])

# alpha: 완전 지지 1 · 부분 지지 1(환각 있음) · 확인 불가 1 → 인용 정확도 1/2, 환각률 1/3
write_jsonl(tmp / "alpha.jsonl", [
    {"meta": True, "version": "alpha"},
    row(1, "answer", "답 하나[1]", ["C1"], 1.0, 0.5, {"read_chunks": 1, "read_chars": 10, "quotes": {
        "total": 3, "verified": 2, "kept": 1, "dropped_unverified": 1, "dropped_uncited": 1, "format_fail": 1, "blocked": 0}}),
    row(2, "answer", "답 둘[1][2]", ["C1", "C2"], 2.0, 1.0),
    row(3, "unknown", "확인 불가", [], 3.0, 1.5),
])
# beta: 셋 다 완전 지지, 환각 없음
write_jsonl(tmp / "beta.jsonl", [
    row(1, "answer", "답 하나[1]", ["C1"], 1.0, 0.5),
    row(2, "clarify", "되묻기", ["C2"], 2.0, 1.0),
    row(3, "answer", "답 셋[1]", ["C2"], 4.0, 2.0),
])

# ---- judge_pack
out = tmp / "judge"
os.environ["RAG_CHUNK_CHARS"] = "20"
jp.main(["--answers", str(tmp / "alpha.jsonl"), str(tmp / "beta.jsonl"), "--index-dir", str(index),
         "--out", str(out), "--seed", "7"])
os.environ.pop("RAG_CHUNK_CHARS")
packets = [json.loads(x) for x in (out / "packets.jsonl").read_text(encoding="utf-8").splitlines()]
key = json.loads((out / "key.json").read_text(encoding="utf-8"))

assert len(packets) == 6 and len(key) == 6
assert [p["packet"] for p in packets] == [f"p{i:03d}" for i in range(1, 7)]
assert sorted(set(v["config"] for v in key.values())) == ["alpha", "beta"]
for p in packets:
    assert set(p) == {"packet", "question", "answer", "answer_type", "evidence"}
raw = (out / "packets.jsonl").read_text(encoding="utf-8")
assert "alpha" not in raw and "beta" not in raw and "total_s" not in raw and "trace" not in raw  # 구성 단서 없음
by_key = {(v["config"], v["id"]): p for p in packets for v in [key[p["packet"]]]}
ev = by_key[("alpha", "Q2")]["evidence"]
assert [e["n"] for e in ev] == [1, 2] and ev[0]["title"] == "가짜 제목 1"          # [n] 순서 = source_chunks 순서
assert "YGPA-001-T001" not in ev[0]["text"] and ev[0]["text"].startswith("첫째 줄\n둘째 줄")  # 설명 줄은 뺌
assert ev[1]["text"] == "가" * 20 + " …(이하 생략)"                                   # RAG_CHUNK_CHARS 상한
assert by_key[("alpha", "Q3")]["evidence"] == []
# 같은 씨앗이면 같은 순서
jp.main(["--answers", str(tmp / "alpha.jsonl"), str(tmp / "beta.jsonl"), "--index-dir", str(index),
         "--out", str(tmp / "judge2"), "--seed", "7"])
assert (tmp / "judge2" / "key.json").read_text(encoding="utf-8") == (out / "key.json").read_text(encoding="utf-8")

# ---- judge_tally: 손으로 쓴 판정
verdict = {("alpha", "Q1"): ("supported", 0), ("alpha", "Q2"): ("partial", 1), ("alpha", "Q3"): ("none", 0),
           ("beta", "Q1"): ("supported", 0), ("beta", "Q2"): ("supported", 0), ("beta", "Q3"): ("supported", 0)}
write_jsonl(tmp / "verdicts.jsonl", [
    {"packet": by_key[k]["packet"], "citation": c, "hallucination": h, "reason": "시험용"} for k, (c, h) in verdict.items()])
xlsx = tmp / "tally.xlsx"
jt.main(["--answers", str(tmp / "alpha.jsonl"), str(tmp / "beta.jsonl"), "--key", str(out / "key.json"),
         "--verdicts", str(tmp / "verdicts.jsonl"), "--out", str(xlsx)])

ws = load_workbook(xlsx)["구성별"]
rows = list(ws.iter_rows(values_only=True))
head = list(rows[0])
t = {r[0]: dict(zip(head, r)) for r in rows[1:]}
a, b = t["alpha"], t["beta"]
assert (a["답변"], a["확인 불가"], a["되묻기"]) == (2, 1, 0)
assert (a["인용 있는 답변"], a["완전 지지"], a["인용 정확도"]) == (2, 1, 0.5)
assert (a["환각 답변"], round(a["환각률"], 4)) == (1, round(1 / 3, 4))
assert (a["평균 응답(초)"], a["P95 응답(초)"], a["평균 첫 출력(초)"]) == (2.0, 3.0, 1.0)   # 3줄: min(int(2.85), 2) = 마지막
assert (a["format_fail 수"], a["뺀 줄 수"]) == (1, 2)
assert (b["답변"], b["확인 불가"], b["되묻기"]) == (2, 0, 1)
assert (b["인용 정확도"], b["환각률"]) == (1.0, 0.0)
assert (b["format_fail 수"], b["뺀 줄 수"]) == (0, 0)          # trace 없는 줄은 0

# 판정이 모자라면 멈춘다
write_jsonl(tmp / "short.jsonl", [{"packet": "p001", "citation": "none", "hallucination": 0, "reason": ""}])
try:
    jt.main(["--answers", str(tmp / "alpha.jsonl"), str(tmp / "beta.jsonl"), "--key", str(out / "key.json"),
             "--verdicts", str(tmp / "short.jsonl"), "--out", str(tmp / "x.xlsx")])
except SystemExit:
    pass
else:
    raise AssertionError("판정이 빠졌는데 멈추지 않음")

print("ok")
