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
        "total": 3, "verified": 2, "kept": 1, "dropped_unverified": 1, "dropped_uncited": 1, "dropped_sentences": 2,
        "stripped_citations": 1, "format_fail": 1, "blocked": 0}}),
    row(2, "answer", "답 둘[1][2]", ["C1", "C2"], 2.0, 1.0),
    row(3, "unknown", "확인 불가", [], 3.0, 1.5, {"read_error": "RuntimeError", "quotes": {"blocked": True}}),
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
           ("beta", "Q1"): ("supported", 0), ("beta", "Q2"): ("none", 0), ("beta", "Q3"): ("supported", 0)}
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
assert (a["구절 막음 수"], a["읽기 실패 수"], a["뺀 문장 수"], a["지운 번호 수"]) == (1, 1, 2, 1)
assert (b["답변"], b["확인 불가"], b["되묻기"]) == (2, 0, 1)
assert (b["인용 정확도"], b["환각률"]) == (1.0, 0.0)
assert (b["format_fail 수"], b["뺀 줄 수"]) == (0, 0)          # trace 없는 줄은 0
assert (b["구절 막음 수"], b["읽기 실패 수"], b["뺀 문장 수"], b["지운 번호 수"]) == (0, 0, 0, 0)


def stops(fn, argv, word):
    """SystemExit로 멈추고, 그 글에 word가 들어 있어야 한다"""
    try:
        fn(argv)
    except SystemExit as e:
        assert word in str(e), (word, str(e))
    else:
        raise AssertionError(f"멈추지 않음: {word}")


def tally(*answers, verdicts=tmp / "verdicts.jsonl", key_path=out / "key.json"):
    return ["--answers", *map(str, answers), "--key", str(key_path), "--verdicts", str(verdicts), "--out", str(tmp / "x.xlsx")]


def verdict_file(name, change):
    """손으로 쓴 판정을 change(packet, 줄)로 고친 판정 파일"""
    rows = [{"packet": by_key[k]["packet"], "citation": c, "hallucination": h, "reason": "시험용"} for k, (c, h) in verdict.items()]
    rows = [r for r in (change(r) for r in rows) if r is not None]
    write_jsonl(tmp / name, rows)
    return tmp / name


# 판정이 모자라면 멈춘다
write_jsonl(tmp / "short.jsonl", [{"packet": "p001", "citation": "none", "hallucination": 0, "reason": ""}])
stops(jt.main, tally(tmp / "alpha.jsonl", tmp / "beta.jsonl", verdicts=tmp / "short.jsonl"), "판정이 없습니다")
# 판정 값이 잘못되면 멈춘다: 문자 "1"·null·true인 hallucination, 모르는 citation, packet 없음, 같은 packet 두 줄, 대응표에 없는 packet
p_a1 = by_key[("alpha", "Q1")]["packet"]
for bad in ("1", None, True, 2):
    path = verdict_file("bad_h.jsonl", lambda r, bad=bad: {**r, "hallucination": bad} if r["packet"] == p_a1 else r)
    stops(jt.main, tally(tmp / "alpha.jsonl", tmp / "beta.jsonl", verdicts=path), "hallucination")
stops(jt.main, tally(tmp / "alpha.jsonl", tmp / "beta.jsonl", verdicts=verdict_file(
    "bad_c.jsonl", lambda r: {**r, "citation": "maybe"} if r["packet"] == p_a1 else r)), "citation")
stops(jt.main, tally(tmp / "alpha.jsonl", tmp / "beta.jsonl", verdicts=verdict_file(
    "no_p.jsonl", lambda r: {k: v for k, v in r.items() if k != "packet"} if r["packet"] == p_a1 else r)), "packet이 없습니다")
rows = [json.loads(x) for x in (tmp / "verdicts.jsonl").read_text(encoding="utf-8").splitlines()]
write_jsonl(tmp / "twice.jsonl", rows + [rows[0]])
stops(jt.main, tally(tmp / "alpha.jsonl", tmp / "beta.jsonl", verdicts=tmp / "twice.jsonl"), "두 줄")
write_jsonl(tmp / "extra.jsonl", rows + [{"packet": "p999", "citation": "none", "hallucination": 0, "reason": ""}])
stops(jt.main, tally(tmp / "alpha.jsonl", tmp / "beta.jsonl", verdicts=tmp / "extra.jsonl"), "대응표(key)에 없는 packet")
# 판정이 답변과 맞지 않으면 멈춘다: 되묻기에 supported, 인용 있는 답변에 none
p_b2, p_b3 = by_key[("beta", "Q2")]["packet"], by_key[("beta", "Q3")]["packet"]
stops(jt.main, tally(tmp / "alpha.jsonl", tmp / "beta.jsonl", verdicts=verdict_file(
    "mis1.jsonl", lambda r: {**r, "citation": "supported"} if r["packet"] == p_b2 else r)), "인용 있는 answer가 아닙니다")
stops(jt.main, tally(tmp / "alpha.jsonl", tmp / "beta.jsonl", verdicts=verdict_file(
    "mis2.jsonl", lambda r: {**r, "citation": "none"} if r["packet"] == p_b3 else r)), "citation이 none")

# 답변 파일이 잘못되면 두 도구 모두 멈춘다: error가 있는 줄, 같은 id 두 번, 겹치는 파일 이름, 구성마다 다른 id 묶음
bad_dir = tmp / "bad"
bad_dir.mkdir()
write_jsonl(bad_dir / "alpha.jsonl", [row(1, "answer", "안내", [], 0.1, 0.1) | {"error": "gpu_unavailable"},
                                      row(2, "answer", "답 둘[1][2]", ["C1", "C2"], 2.0, 1.0), row(3, "unknown", "확인 불가", [], 3.0, 1.5)])
pack = lambda *files: ["--answers", *map(str, files), "--index-dir", str(index), "--out", str(tmp / "judge_bad")]  # noqa: E731
stops(jp.main, pack(bad_dir / "alpha.jsonl", tmp / "beta.jsonl"), "gpu_unavailable")
stops(jt.main, tally(bad_dir / "alpha.jsonl", tmp / "beta.jsonl"), "gpu_unavailable")
write_jsonl(bad_dir / "gamma.jsonl", [row(1, "answer", "답[1]", ["C1"], 1.0, 0.5), row(1, "answer", "답[1]", ["C1"], 1.0, 0.5)])
stops(jp.main, pack(bad_dir / "gamma.jsonl"), "두 번")
stops(jp.main, pack(tmp / "alpha.jsonl", bad_dir / "alpha.jsonl"), "겹칩니다")
write_jsonl(bad_dir / "delta.jsonl", [row(1, "answer", "답 하나[1]", ["C1"], 1.0, 0.5), row(2, "clarify", "되묻기", ["C2"], 2.0, 1.0)])
stops(jt.main, tally(tmp / "alpha.jsonl", bad_dir / "delta.jsonl"), "id 묶음")

# judge_pack: 답변 머리의 색인 버전이 --index-dir과 다르면 멈추고, 색인에 없는 청크는 경고한다. --key로 대응표를 따로 둔다
write_jsonl(bad_dir / "eps.jsonl", [{"meta": True, "index_version": "다른-색인"}, row(1, "answer", "답[1]", ["C1"], 1.0, 0.5)])
stops(jp.main, pack(bad_dir / "eps.jsonl"), "다른-색인")
write_jsonl(bad_dir / "zeta.jsonl", [{"meta": True, "index_version": "index"}, row(1, "answer", "답[1][2]", ["C1", "없는청크"], 1.0, 0.5)])
import contextlib  # noqa: E402
import io  # noqa: E402
printed = io.StringIO()
with contextlib.redirect_stdout(printed):
    jp.main(pack(bad_dir / "zeta.jsonl") + ["--key", str(tmp / "keys" / "zeta_key.json")])
assert "경고" in printed.getvalue() and "없는청크" in printed.getvalue(), printed.getvalue()
assert (tmp / "keys" / "zeta_key.json").exists() and not (tmp / "judge_bad" / "key.json").exists()
z = json.loads((tmp / "judge_bad" / "packets.jsonl").read_text(encoding="utf-8").splitlines()[0])
assert [e["n"] for e in z["evidence"]] == [1, 2] and z["evidence"][1]["text"] == "(색인에 없는 청크)"

print("ok")
