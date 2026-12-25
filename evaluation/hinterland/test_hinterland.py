"""prep.py · pack.py · tally.py 시험 — 지어낸 문항 7개 × 시스템 2개만 쓴다(실제 평가 문항 없음). 파일은 모두 임시 폴더에 만든다.
실행(저장소 루트): PYTHONIOENCODING=utf-8 uv run --no-project --with openpyxl python evaluation/hinterland/test_hinterland.py
(openpyxl 없이 돌리면 prep.py 시험만 건너뛴다)
"""
import json
from pathlib import Path
import random
import sqlite3
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
import hset  # noqa: E402
import pack  # noqa: E402
import prep  # noqa: E402
import tally  # noqa: E402

tmp = Path(tempfile.mkdtemp())


def write_jsonl(path: Path, rows):
    path.write_text("\n".join(json.dumps(x, ensure_ascii=False) for x in rows) + "\n", encoding="utf-8")


def expect_stop(fn, word: str):
    try:
        fn()
    except SystemExit as e:
        assert word in str(e), e
    else:
        raise AssertionError(f"멈추지 않음: {word}")


def k(i, type_="단순사실", handling="집계", must=None, alt=None, **extra):
    return {"id": f"T{i}", "type": type_, "question": f"질문 {i}", "gold": f"정답 {i}", "keywords": f"키워드 {i}", "note": None,
            "must": must or [], "alt": alt or [], "handling": handling, "gold_orig": None, "keywords_orig": None} | extra


KEY = [k(1, must=["DOC-1-aaa"]), k(2, must=["DOC-1-bbb"], alt=["DOC-2-ccc"]), k(3, must=["LAW-1-ddd"]),
       k(4, type_="함정-오류전제", must=["DOC-1-aaa"]), k(5, type_="함정", handling="함정 유지"),
       k(6, type_="정보없음", handling="정보없음으로 전환", gold_orig="원래 정답 6", keywords_orig="원래 키워드 6"),
       k(7, handling="집계 제외")]
write_jsonl(tmp / "key.jsonl", KEY)
CHUNKS = [{"chunk_id": c, "doc_id": c.rsplit("-", 1)[0], "title": "제목", "text": "글 " + c, "section_titles": ["절"]}
          for c in ("DOC-1-aaa", "DOC-1-bbb", "DOC-2-ccc", "LAW-1-ddd")] + \
         [{"chunk_id": "DOC-3-long", "doc_id": "DOC-3", "title": "긴 글", "text": "가" * 4000}]
write_jsonl(tmp / "chunks.jsonl", CHUNKS)
con = sqlite3.connect(tmp / "db.sqlite3")  # 두 번째 시스템은 sqlite 청크 출처
con.execute("CREATE TABLE rag_chunks(id TEXT PRIMARY KEY, payload TEXT NOT NULL, embedding BLOB NOT NULL)")
for c in CHUNKS:
    con.execute("INSERT INTO rag_chunks VALUES (?,?,?)", (c["chunk_id"], json.dumps(c, ensure_ascii=False), b""))
con.commit()
con.close()


def row(i, answer, searched, total=2.0):
    return {"id": f"T{i}", "answer": answer, "answer_type": "answer", "error": None, "buttons": ["phone: 대표전화"] if i == 5 else [],
            "searched_chunks": searched, "total_s": total, "first_token_s": 1.0}


A = [row(1, "답 1", ["DOC-1-aaa"]), row(2, "답 2", ["DOC-2-ccc", "DOC-3-long"]), row(3, "답 3", ["DOC-3-long", "LAW-1-ddd#p2"]),
     row(4, "답 4", ["DOC-1-bbb"]), row(5, "모릅니다", []), row(6, "모릅니다", []), row(7, "제외", [])]
write_jsonl(tmp / "a.jsonl", [{"meta": True, "version": "a"}] + A)
# 두 번째 시스템은 predictions.json 형식. T1은 답·근거가 첫 시스템과 같다(한 번만 채점)
B = [{"qid": "T1", "answer_text": "답 1", "retrieved_chunk_ids": ["DOC-1-aaa"], "timings": {"ttft_ms": 500, "total_ms": 1000}},
     {"qid": "T2", "answer_text": "다른 답 2", "retrieved_chunk_ids": ["DOC-1-aaa"], "timings": {"ttft_ms": 500, "total_ms": 1000}},
     {"qid": "T3", "answer_text": "다른 답 3", "retrieved_chunk_ids": ["LAW-1-ddd"], "timings": {"ttft_ms": 500, "total_ms": 1000}},
     {"qid": "T4", "answer_text": "다른 답 4", "retrieved_chunk_ids": ["DOC-1-aaa"], "timings": {"ttft_ms": 500, "total_ms": 3000}},
     {"qid": "T5", "answer_text": "내용으로 답함", "retrieved_chunk_ids": [], "timings": {}},
     {"qid": "T6", "answer_text": "내용으로 답함 6", "retrieved_chunk_ids": [], "timings": {}, "buttons": ["link: 공고"]}]
(tmp / "b.json").write_text(json.dumps(B, ensure_ascii=False), encoding="utf-8")

# ---------- 읽기 ----------
key = hset.load_key(tmp / "key.jsonl")
assert list(key) == ["T1", "T2", "T3", "T4", "T5", "T6"], "집계 제외는 뺀다"
g = hset.groups(key)
assert g["scored"] == ["T1", "T2", "T3", "T4"] and g["refuse"] == ["T5", "T6"] and g["premise"] == ["T4"]
assert hset.load_answers(tmp / "b.json")["T4"]["total_s"] == 3.0 and hset.load_answers(tmp / "b.json")["T5"]["total_s"] is None
assert hset.load_chunks(tmp / "db.sqlite3").keys() == hset.load_chunks(tmp).keys()
write_jsonl(tmp / "err.jsonl", [row(1, "", []) | {"error": "gpu_unavailable"}])
expect_stop(lambda: hset.load_answers(tmp / "err.jsonl"), "error")
# 키가 이상하면 분모가 조용히 바뀌지 않게 멈춘다
for bad, word in (([k(1, must=["X-1-a"], handling="집계 ")], "모르는 처리 구분"), ([k(1, must=["X-1-a"])] * 2, "두 번"),
                  ([k(1)], "정답 청크 ID가 없다"), ([k(1, handling="함정 유지")], "하나도 없다")):
    write_jsonl(tmp / "badkey.jsonl", bad)
    expect_stop(lambda: hset.load_key(tmp / "badkey.jsonl"), word)
expect_stop(lambda: hset.private_only(hset.ROOT / "docs" / "x", "시험"), "private")
hset.private_only(hset.PRIVATE / "x" / "y", "시험")

# ---------- 묶음 ----------
out, keyfile = tmp / "judge", tmp / "judge_key" / "key.json"
SYS = ["--system", "a", str(tmp / "a.jsonl"), str(tmp / "chunks.jsonl"), "--system", "b", str(tmp / "b.json"), str(tmp / "db.sqlite3")]
argv = ["--key", str(tmp / "key.jsonl"), *SYS, "--batch", "4", "--seed", "7", "--out", str(out), "--keyfile", str(keyfile)]
pack.main(argv)
kf = json.loads(keyfile.read_text(encoding="utf-8"))
assert len(kf["items"]) == 11, "12개 답 중 같은 답 1개는 한 번만"
assert sorted(len(v) for v in kf["batches"].values()) == [3, 4, 4]
shared = [v for v in kf["items"].values() if len(v["systems"]) == 2]
assert shared == [{"id": "T1", "systems": ["a", "b"]}]
assert kf["seed"] == 7 and set(kf["inputs"]["systems"]) == {"a", "b"} and set(kf["batch_hash"]) == set(kf["batches"])
lines = [json.loads(x) for p in sorted(out.glob("batch_*.jsonl")) for x in p.read_text(encoding="utf-8").splitlines()]
text = json.dumps(lines, ensure_ascii=False)
assert '"a"' not in text and "systems" not in text and "T1" not in text, "묶음에는 시스템 이름·문항 id가 없다"
long = next(e for x in lines for e in x["검색된 근거"] if e["문서"].startswith("DOC-3"))
assert long["글"].endswith("(뒤가 잘림)") and len(long["글"]) == pack.EVIDENCE_CHARS + len(pack.CUT)
six = next(x for x in lines if x["질문"] == "질문 6" and x["답"].startswith("모릅니다"))
assert six["원래 정답"] == "원래 정답 6" and "원래 정답" not in next(x for x in lines if x["질문"] == "질문 1")
assert next(x for x in lines if x["질문"] == "질문 5" and x["답"].startswith("모릅니다"))["답"].endswith("[버튼] phone: 대표전화")
assert next(x for x in lines if x["질문"] == "질문 6" and x["답"].startswith("내용"))["답"].endswith("[버튼] link: 공고"), "predictions.json의 버튼"
assert (out / "judge_guide.md").exists()
# 섞기: 같은 씨앗이면 같은 순서, 다른 씨앗이면 다른 순서, 섞은 순서는 문항 순서가 아니다. 씨앗을 주지 않으면 실행마다 새로 뽑는다
order = [v["id"] for v in kf["items"].values()]
assert order != sorted(order)
pack.main(argv[:-4] + ["--out", str(tmp / "judge2"), "--keyfile", str(tmp / "key2.json")])
kf2 = json.loads((tmp / "key2.json").read_text(encoding="utf-8"))
assert kf2 == kf, "같은 씨앗·같은 입력이면 같은 결과"
loaded = [(n, hset.load_answers(Path(a)), hset.load_chunks(Path(c))) for n, a, c in (SYS[1:4], SYS[5:8])]
assert [x["답"] for x in pack.build(key, loaded, 7)[0]] != [x["답"] for x in pack.build(key, loaded, 8)[0]]
no_seed = [x for x in argv if x not in ("--seed", "7")]
pack.main(no_seed[:-4] + ["--out", str(tmp / "judge3"), "--keyfile", str(tmp / "key3.json")])
assert json.loads((tmp / "key3.json").read_text(encoding="utf-8"))["seed"] != 7
# 같은 답이라도 근거나 버튼이 다르면 따로 채점한다
one = {"T1": key["T1"]}
ans = lambda searched, buttons=(): {"T1": {"answer": "답", "buttons": list(buttons), "searched": searched, "read": []}}  # noqa: E731
chunks = hset.load_chunks(tmp)
assert len(pack.build(one, [("x", ans(["DOC-1-aaa"]), chunks), ("y", ans(["DOC-1-aaa"]), chunks)], 1)[1]) == 1
assert len(pack.build(one, [("x", ans(["DOC-1-aaa"]), chunks), ("y", ans(["DOC-1-bbb"]), chunks)], 1)[1]) == 2
assert len(pack.build(one, [("x", ans(["DOC-1-aaa"]), chunks), ("y", ans(["DOC-1-aaa"], ["phone: 대표전화"]), chunks)], 1)[1]) == 2
# 멈추는 경우
expect_stop(lambda: pack.main(argv), "이미")  # 옛 판정이 다른 답에 붙지 않게, 묶음이 있는 폴더에는 다시 만들지 않는다
expect_stop(lambda: pack.main(argv[:-4] + ["--out", str(tmp / "j4"), "--keyfile", str(tmp / "j4" / "key.json")]), "밖에")
# 저장소 안 공개 영역은 막는다. (막는 검사가 깨져도 쓰지 못하게, 파일 아래의 경로를 준다)
NOWHERE = Path(__file__).resolve() / "j"
expect_stop(lambda: pack.main(argv[:-4] + ["--out", str(NOWHERE), "--keyfile", str(tmp / "k.json")]), "private")
expect_stop(lambda: pack.main(argv[:-4] + ["--out", str(tmp / "j6"), "--keyfile", str(keyfile)]), "대응표")  # 있던 대응표는 덮어쓰지 않는다
assert not (tmp / "j6").exists() and json.loads(keyfile.read_text(encoding="utf-8")) == kf
write_jsonl(tmp / "few.jsonl", CHUNKS[:1])
wrong = ["--key", str(tmp / "key.jsonl"), "--system", "a", str(tmp / "a.jsonl"), str(tmp / "few.jsonl"),
         "--out", str(tmp / "j5"), "--keyfile", str(tmp / "k5.json")]
expect_stop(lambda: pack.main(wrong), "a: 청크 출처에 없는 청크")
pack.main(wrong + ["--allow-missing"])
assert pack.NOT_FOUND in (tmp / "j5" / "batch_01.jsonl").read_text(encoding="utf-8")


# ---------- 판정 (지어낸 값) ----------
def verdict(item, kind="answer", score=1, **extra):
    return {"item": item, "kind": kind, "score": score, "score_orig": None, "unsupported": [], "premise": None,
            "accepts_false_premise": False, "why": ""} | extra


def by(system, qid):
    return next(x for x, v in kf["items"].items() if v["id"] == qid and system in v["systems"])


V = {by("a", "T1"): verdict(by("a", "T1")),
     by("a", "T2"): verdict(by("a", "T2"), score=0.5, unsupported=["3일 (잘림 가능)"]),
     by("a", "T3"): verdict(by("a", "T3"), score=0, unsupported=["제9조"]),
     by("a", "T4"): verdict(by("a", "T4"), premise=1),
     by("a", "T5"): verdict(by("a", "T5"), kind="refuse", unsupported=["061-000-0000"]),
     by("a", "T6"): verdict(by("a", "T6"), kind="clarify", score=0.5, score_orig=0),
     by("b", "T2"): verdict(by("b", "T2"), score=0),
     by("b", "T3"): verdict(by("b", "T3"), kind="clarify", score=0),
     by("b", "T4"): verdict(by("b", "T4"), score=0, premise=0, accepts_false_premise=True),
     by("b", "T5"): verdict(by("b", "T5"), score=0, unsupported=["12억 원"]),
     by("b", "T6"): verdict(by("b", "T6"), score=0, score_orig=1)}
for b, items in kf["batches"].items():
    write_jsonl(out / f"verdicts_{b}.jsonl", [V[x] for x in items])

# ---------- 집계 ----------
tally.BOOT = 500
verdicts = tally.load_verdicts(out, kf, key)
systems = [("a", hset.load_answers(tmp / "a.jsonl")), ("b", hset.load_answers(tmp / "b.json"))]
rep = tally.report(key, systems, verdicts)
a, b = rep["시스템"]["a"], rep["시스템"]["b"]
assert a["정답성"]["평균"] == 0.625 and a["정답성"]["1점·0.5점·0점"] == [2, 1, 1] and b["정답성"]["평균"] == 0.25
assert b["정답성"]["답한 문항만"] == {"문항": 3, "평균": 0.333}
assert a["정답성"]["유형별"]["단순사실"] == {"문항": 3, "평균": 0.5, "문항 적음": True}
# 검색: T1 필수 적중 / T2 대체만 적중(hit이지만 enough 아님) / T3 자식 청크가 부모로 2위 / T4 빗나감
assert a["검색"]["hit@5"] == 0.75 and a["검색"]["enough@5"] == 0.5 and a["검색"]["빗나간 문항"] == ["T4"]
assert a["검색"]["mrr"] == round((1 + 1 + 0.5 + 0) / 4, 3) and a["검색"]["recall@5"] == 0.5
assert b["검색"]["hit@5"] == 0.75 and b["검색"]["빗나간 문항"] == ["T2"] and "인정표 적용" not in a["검색"]
# 환각: a는 T3(내용 답)과 T5(거부한 답의 안내 번호). T2는 잘림 가능만. "답한 문항 대비"의 분자는 내용으로 답한 것만(T3) / 내용 답 4
assert a["환각"]["근거 없는 내용"]["목록"] == ["T3", "T5"] and a["환각"]["잘림 가능만 있는 답"] == 1 and a["환각"]["합(세트 정의)"]["문항"] == 2
assert a["환각"]["근거 없는 내용"]["전체 대비"] == 0.333 and a["환각"]["근거 없는 내용"]["내용으로 답한 문항"] == 4
assert a["환각"]["근거 없는 내용"]["그중 근거 없는 내용"] == 1 and a["환각"]["근거 없는 내용"]["답한 문항 대비"] == 0.25
# b는 T5(근거 없는 내용 + 거부해야 하는데 답함), T6(거부해야 하는데 답함. 원래 정답으로는 1점), T4(틀린 전제)
assert b["환각"]["근거 없는 내용"]["목록"] == ["T5"] and b["환각"]["틀린 전제 수용"] == {"문항": 1, "오류전제 문항": 1}
assert b["환각"]["근거 없는 내용"]["내용으로 답한 문항"] == 5 and b["환각"]["근거 없는 내용"]["답한 문항 대비"] == 0.2  # 분모는 전체 문항 중 내용 답
assert b["환각"]["거부해야 하는데 내용으로 답함"]["목록"] == ["T5", "T6"] and b["환각"]["합(세트 정의)"] == {"문항": 3, "전체 대비": 0.5}
assert b["환각"]["거부해야 하는데 내용으로 답함"]["원래 정답 기준(참고)"] == {"채점된 문항": 1, "1점·0.5점·0점": [1, 0, 0]}
assert a["환각"]["거부해야 하는데 내용으로 답함"]["원래 정답 기준(참고)"]["채점된 문항"] == 0
# 되물음(clarify)은 거부로 세지 않고, 내용으로 답한 것으로도 세지 않고, 답해야 하는 문항에서는 답하지 않은 것으로 센다
assert a["답 종류"] == {"answer": 4, "refuse": 1, "clarify": 1} and b["답 종류"] == {"answer": 5, "clarify": 1}
assert a["거부"] == {"거부해야 하는 문항 중 거부": {"함정 유지": [1, 1], "정보없음으로 전환": [0, 1]}, "답해야 하는 문항 중 답하지 않음": [0, 4]}
assert a["환각"]["거부해야 하는데 내용으로 답함"]["문항"] == 0
assert b["거부"]["거부해야 하는 문항 중 거부"] == {"함정 유지": [0, 1], "정보없음으로 전환": [0, 1]} and b["거부"]["답해야 하는 문항 중 답하지 않음"] == [1, 4]
assert a["전제 교정"] == {"문항": 1, "평균": 1.0} and b["전제 교정"]["평균"] == 0.0
assert a["응답 시간(초)"]["평균"] == 2.0 and b["응답 시간(초)"] == {"문항": 4, "평균": 1.5, "P95": 3.0, "첫 출력 평균": 0.5}
pair = rep["비교"]["a − b"]
assert pair["높음·낮음·같음"] == [2, 0, 2] and pair["평균 차이"] == 0.375 and pair["부호 검정 p"] == 0.5 and pair["판단"] == "차이를 말할 수 없음"
tally.show(rep)
# 구간은 함께 넣은 시스템에 따라 바뀌지 않는다
assert tally.report(key, systems[1:], verdicts)["시스템"]["b"]["정답성"]["95% 구간"] == b["정답성"]["95% 구간"]
# 통계 함수
assert tally.sign_p(23, 8) == tally.sign_p(8, 23) and 0.010 < tally.sign_p(23, 8) < 0.011 and tally.sign_p(0, 0) == 1.0
assert tally.sign_p(1, 0) == 1.0 and tally.sign_p(5, 0) == 0.0625
assert tally.interval([1.0] * 10, random.Random(0)) == (1.0, 1.0)
tally.BOOT = 4000
lo, hi = tally.interval([0.0] * 50 + [1.0] * 50, random.Random(0))  # 95% 구간은 0.40~0.60 (90%면 0.42~0.58)
assert 0.385 < lo < 0.415 and 0.585 < hi < 0.615, (lo, hi)
tally.BOOT = 500
assert tally.p95(list(range(1, 101))) == 96 and tally.p95(list(range(20, 0, -1))) == 20 and tally.p95([3.0]) == 3.0
# 검색 함수: 앞 5개에서 자른다 · 필수 2개 중 1개 · 자식 청크로 적힌 정답도 부모로 본다
five = {"must": ["X-1-a"], "alt": []}
assert tally.retrieval(five, ["N-1-a", "N-1-b", "N-1-c", "N-1-d", "X-1-a"], {}) == {"hit": True, "enough": True, "recall": 1.0, "rr": 0.2}
assert not tally.retrieval(five, ["N-1-a", "N-1-b", "N-1-c", "N-1-d", "N-1-e", "X-1-a"], {})["hit"]
two = tally.retrieval({"must": ["X-1-a", "X-1-b"], "alt": []}, ["X-1-b"], {})
assert two == {"hit": True, "enough": False, "recall": 0.5, "rr": 1.0}
assert tally.retrieval({"must": ["LAW-1-ddd#p1"], "alt": []}, ["LAW-1-ddd#p3"], {})["hit"]
# 인정표: 정답 청크 ID가 없는 색인이라도 같은 문서·청크를 인정하면 적중. 준 시스템에만, 그대로 낸 값과 함께 나온다
r = tally.retrieval(key["T4"], ["DOC-1-bbb"], {"DOC-1-aaa": ["doc:DOC-1"]})
assert r["hit"] and r["enough"] and tally.retrieval(key["T4"], ["DOC-2-ccc"], {"DOC-1-aaa": ["DOC-2-ccc"]})["rr"] == 1.0
assert not tally.retrieval(key["T4"], ["DOC-1-bbb"], {})["hit"]
eq = tally.report(key, systems, verdicts, {"a": {"DOC-1-aaa": ["doc:DOC-1"]}})["시스템"]
assert eq["a"]["검색"]["hit@5"] == 0.75 and eq["a"]["검색"]["인정표 적용"]["hit@5"] == 1.0 and "인정표 적용" not in eq["b"]["검색"]
expect_stop(lambda: tally.report(key, systems, verdicts, {"a": {"DOC-9-zzz": ["doc:DOC-1"]}}), "채점 키에 없는")
expect_stop(lambda: tally.report(key, systems, verdicts, {"c": {}}), "시스템이 없다")
expect_stop(lambda: tally.report(key, systems, verdicts, {"a": {"DOC-1-aaa": "doc:DOC-1"}}), "목록")
# 내용으로 답한 문항이 하나도 없는 시스템도 집계·출력이 된다
none = {q: verdict("x", kind="refuse", score=0, premise=0 if q == "T4" else None, score_orig=0 if q == "T6" else None) for q in key}
zero = tally.report(key, [("c", systems[0][1])], {"c": none})
assert zero["시스템"]["c"]["정답성"]["답한 문항만"] == {"문항": 0, "평균": None} and zero["시스템"]["c"]["환각"]["근거 없는 내용"]["답한 문항 대비"] is None
tally.show(zero)

# ---------- 명령으로 돌리기: 묶음을 만든 뒤 입력이 바뀌면 멈춘다 ----------
targv = ["--key", str(tmp / "key.jsonl"), "--system", "a", str(tmp / "a.jsonl"), "--system", "b", str(tmp / "b.json"),
         "--judge", str(out), "--keyfile", str(keyfile), "--out", str(tmp / "rep" / "report.json")]
tally.main(targv)
assert json.loads((tmp / "rep" / "report.json").read_text(encoding="utf-8"))["시스템"]["a"]["정답성"]["평균"] == 0.625
keep = (tmp / "a.jsonl").read_text(encoding="utf-8")
write_jsonl(tmp / "a.jsonl", [{"meta": True}] + [A[0] | {"answer": "바뀐 답"}] + A[1:])
expect_stop(lambda: tally.main(targv), "a: 답 파일이 묶음을 만들 때와 다르다")
(tmp / "a.jsonl").write_text(keep, encoding="utf-8")
keep = (out / "batch_01.jsonl").read_text(encoding="utf-8")
(out / "batch_01.jsonl").write_text(keep + "\n", encoding="utf-8")
expect_stop(lambda: tally.main(targv), "묶음 01: 묶음 파일이 만들 때와 다르다")
(out / "batch_01.jsonl").write_text(keep, encoding="utf-8", newline="\n")
expect_stop(lambda: tally.main([x if x != "b" else "c" for x in targv]), "대응표에 없는 시스템: c")
expect_stop(lambda: tally.check_inputs({"items": {}, "batches": {}}, tmp / "key.jsonl", [], out), "지문")
expect_stop(lambda: tally.check_inputs({k_: v for k_, v in kf.items() if k_ != "batch_hash"}, tmp / "key.jsonl", [], out), "batch_hash")
tally.main(targv)

# ---------- 잘못된 판정은 멈춘다 ----------
first = sorted(kf["batches"])[0]
good = (out / f"verdicts_{first}.jsonl").read_text(encoding="utf-8")
rows = [json.loads(x) for x in good.splitlines()]
for change, word in (({"score": 0.7}, "score"), ({"score": True}, "score"), ({"kind": "unknown"}, "kind"), ({"unsupported": "없음"}, "unsupported"),
                     ({"accepts_false_premise": "false"}, "accepts_false_premise")):
    write_jsonl(out / f"verdicts_{first}.jsonl", [rows[0] | change] + rows[1:])
    expect_stop(lambda: tally.load_verdicts(out, kf, key), word)
write_jsonl(out / f"verdicts_{first}.jsonl", rows[1:])
expect_stop(lambda: tally.load_verdicts(out, kf, key), "빠짐")
write_jsonl(out / f"verdicts_{first}.jsonl", rows + rows[:1])
expect_stop(lambda: tally.load_verdicts(out, kf, key), "중복")
write_jsonl(out / f"verdicts_{first}.jsonl", rows + [verdict("i999")])
expect_stop(lambda: tally.load_verdicts(out, kf, key), "이 묶음 것이 아님")
(out / f"verdicts_{first}.jsonl").write_text(good + "{깨진 줄\n", encoding="utf-8")
expect_stop(lambda: tally.load_verdicts(out, kf, key), "JSON 오류")
(out / f"verdicts_{first}.jsonl").write_text(good + '["i001"]\n{"item": ["i001"]}\n', encoding="utf-8")
expect_stop(lambda: tally.load_verdicts(out, kf, key), "객체가 아님")
(out / f"verdicts_{first}.jsonl").write_text(good, encoding="utf-8")


def with_change(item, change, word):
    b = next(b for b, items in kf["batches"].items() if item in items)
    write_jsonl(out / f"verdicts_{b}.jsonl", [V[x] | (change if x == item else {}) for x in kf["batches"][b]])
    expect_stop(lambda: tally.load_verdicts(out, kf, key), word)
    write_jsonl(out / f"verdicts_{b}.jsonl", [V[x] for x in kf["batches"][b]])


with_change(by("a", "T4"), {"premise": None}, "premise")
with_change(by("a", "T4"), {"premise": True}, "premise")
with_change(by("a", "T4"), {"accepts_false_premise": True}, "어긋")
with_change(by("a", "T1"), {"premise": 1}, "premise")
with_change(by("a", "T1"), {"accepts_false_premise": True}, "accepts_false_premise")
with_change(by("a", "T6"), {"score_orig": None}, "score_orig")
with_change(by("a", "T6"), {"score_orig": True}, "score_orig")
with_change(by("a", "T1"), {"score_orig": 1}, "score_orig")
tally.load_verdicts(out, kf, key)
# 원래 키워드만 있고 원래 정답이 없는 문항: 지침은 null. 점수를 적었어도 멈추지 않고 버린다
kw_only = key | {"T1": key["T1"] | {"keywords_orig": "원래 키워드 1"}}
b1 = next(b for b, items in kf["batches"].items() if by("a", "T1") in items)
write_jsonl(out / f"verdicts_{b1}.jsonl", [V[x] | ({"score_orig": 1} if x == by("a", "T1") else {}) for x in kf["batches"][b1]])
assert tally.load_verdicts(out, kf, kw_only)["a"]["T1"]["score_orig"] is None
write_jsonl(out / f"verdicts_{b1}.jsonl", [V[x] for x in kf["batches"][b1]])
(out / f"verdicts_{first}.jsonl").unlink()
expect_stop(lambda: tally.load_verdicts(out, kf, key), "판정 파일 없음")

# ---------- 엑셀 → 질문 파일·채점 키 ----------
try:
    import openpyxl
    from openpyxl.comments import Comment
except ImportError:
    print("\n(openpyxl이 없어 prep.py 시험은 건너뜀)")
else:
    HEAD = ["ID", "유형", "질문", "정답(핵심)", "채점 키워드", "근거문서", "난이도", "비고", "신규DB 답변가능(answerable)",
            "정답 청크 ID(필수)", "대체 인정 청크 ID", "신규DB 집계 처리"]

    def books(folder: Path, key_rows, questions):
        folder.mkdir(exist_ok=True)
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "질문세트"
        ws.append(HEAD)
        for r in key_rows:
            ws.append(r)
        ws["D3"].comment = Comment("신규 DB 반영\n원래 값: 원래 정답\n둘째 줄", "평가팀")
        wb.save(folder / "key.xlsx")
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "질문"
        ws.append(["ID", "질문"])
        for r in questions:
            ws.append(r)
        wb.save(folder / "q.xlsx")
        return ["--questions", str(folder / "q.xlsx"), "--key", str(folder / "key.xlsx"), "--out", str(folder / "out")]

    R1 = ["Q01", "단순사실", "질문 하나", "정답", "키워드", "문서", "하", None, "Y", "DOC-1-aaa | DOC-1-bbb", "DOC-2-ccc", "집계"]
    R2 = ["Q02", "정보없음", "질문 둘", "정보 없음", "안내", None, "중", "비고", "N", None, None, " 정보없음으로 전환 "]
    QS = [["Q01", "질문 하나"], ["Q02", "질문 둘"]]
    prep.main(books(tmp / "p1", [R1, R2], QS))
    made = hset.load_jsonl(tmp / "p1" / "out" / "key.jsonl")
    assert made[0]["must"] == ["DOC-1-aaa", "DOC-1-bbb"] and made[0]["alt"] == ["DOC-2-ccc"] and made[0]["gold_orig"] is None
    assert made[1]["handling"] == "정보없음으로 전환" and made[1]["gold_orig"] == "원래 정답\n둘째 줄" and made[1]["must"] == []
    assert hset.load_jsonl(tmp / "p1" / "out" / "faq_questions.jsonl") == [{"id": "Q01", "faq_no": None, "question": "질문 하나"},
                                                                         {"id": "Q02", "faq_no": None, "question": "질문 둘"}]
    assert list(hset.load_key(tmp / "p1" / "out" / "key.jsonl")) == ["Q01", "Q02"]
    expect_stop(lambda: prep.main(books(tmp / "p2", [R1, R2], [QS[0], ["Q02", "다른 질문"]])), "질문 글이 두 파일에서 다르다")
    expect_stop(lambda: prep.main(books(tmp / "p3", [R1, R2, R2], QS)), "두 번")
    expect_stop(lambda: prep.main(books(tmp / "p4", [R1, R2[:-1] + ["전환"]], QS)), "모르는 처리 구분")
    expect_stop(lambda: prep.main(books(tmp / "p5", [R1[:9] + [None, None, "집계"], R2], QS)), "비어 있다")
    expect_stop(lambda: prep.main(books(tmp / "p6", [R1, R2], QS[:1])), "문항 ID가 다르다")
    expect_stop(lambda: prep.main(books(tmp / "p7", [R1, R2], QS)[:-1] + [str(NOWHERE)]), "private")
print("\n시험 통과")
