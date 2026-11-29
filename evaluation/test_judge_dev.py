"""dev_answers.py · judge_split.py · judge_merge.py 시험 — 지어낸 줄만 쓴다. 파일은 모두 임시 폴더에 만든다.
실행(저장소 루트): PYTHONIOENCODING=utf-8 uv run --no-project python evaluation/test_judge_dev.py"""
import json
from pathlib import Path
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
import dev_answers as da  # noqa: E402
import judge_merge as jm  # noqa: E402
import judge_split as js  # noqa: E402

tmp = Path(tempfile.mkdtemp())


def report(name: str, rows: list[dict], index: str = "idx-a") -> Path:
    path = tmp / name
    path.write_text(json.dumps({"dataset": name, "index_version": index, "run_at": "2026-01-01", "rows": rows}, ensure_ascii=False), encoding="utf-8")
    return path


def row(i: str, kind: str = "answer", **more) -> dict:
    return {"id": i, "group": "g", "question": f"질문 {i}", "answer": f"답 {i} [1]", "answer_type": kind, "total_s": 1.0, "first_token_s": 0.5,
            "trace": {"read_chunks": ["c1", "c2"]}, **more}


# ---- dev_answers: 근거 정하기
a = report("a.json", [row("q1"), row("q2", "unknown"), row("q3", "clarify")])
b = report("b.json", [row("q1"), row("q4", source_chunks=["c9"])])  # q1은 두 묶음에 있다 → 처음 것만
head, rows, dup = da.convert([b, a])  # 파일 이름 순서로 읽는다
assert [r["id"] for r in rows] == ["q1", "q2", "q3", "q4"] and dup == 1
by = {r["id"]: r for r in rows}
assert by["q1"]["source_chunks"] == ["c1", "c2"]  # 구절 대조가 꺼진 답: 읽은 순서
assert by["q2"]["source_chunks"] == []  # 확인 불가: 근거 없음
assert by["q3"]["source_chunks"] == ["c1", "c2"]  # 되묻기: 읽은 근거
assert by["q4"]["source_chunks"] == ["c9"]  # 보고서에 있으면 그것
assert head["meta"] and head["index_version"] == "idx-a" and all(r["error"] is None for r in rows)
# 구절 대조가 번호를 다시 매긴 답인데 source_chunks가 없으면 멈춘다. format_fail이면 번호가 그대로라 읽은 순서를 쓴다
for trace, ok in (({"read_chunks": ["c1"], "quotes": {"format_fail": False}}, False),
                  ({"read_chunks": ["c1"], "quotes": {"format_fail": True}}, True)):
    try:
        got = da.source_chunks(row("q5", trace=trace))
    except SystemExit as e:
        assert not ok and "source_chunks" in str(e)
    else:
        assert ok and got == ["c1"]
try:
    da.convert([a, report("c.json", [row("q9")], index="idx-b")])
except SystemExit as e:
    assert "색인 버전" in str(e)
else:
    raise AssertionError("색인이 다른데 멈추지 않음")

# ---- judge_split: 나누기, 긴 줄 끊기
packets = [{"packet": f"p{i:03d}", "question": f"질문 {i}", "answer": "답 [1]" if i != 3 else "모릅니다", "answer_type": "answer" if i != 3 else "unknown",
            "evidence": [{"n": 1, "title": "제목", "text": "가 " * 1200}] if i != 3 else []} for i in range(1, 5)]
(tmp / "packets.jsonl").write_text("\n".join(json.dumps(p, ensure_ascii=False) for p in packets) + "\n", encoding="utf-8")
work = tmp / "work"
js.main(["--packets", str(tmp / "packets.jsonl"), "--out", str(work), "--chars", "5500"])
batches = json.loads((tmp / "work_batches.json").read_text(encoding="utf-8"))
assert batches == {"01": ["p001", "p002", "p003"], "02": ["p004"]}, batches  # 답 둘(약 2,500자씩) + 근거 없는 답은 5,500자 안, 넷째는 넘는다
text = (work / "batch_01.md").read_text(encoding="utf-8")
assert text.startswith("<!-- 답변 3개 · 묶음 번호 p001 ~ p003 -->") and "# 묶음 p002" in text and "### 근거 [1] — 제목" in text
assert max(len(line) for line in text.split("\n")) <= js.WRAP and text.count("가") == 2400  # 끊어도 글자는 그대로
assert "(근거 없음)" in text and text.count("=" * 80) == 2 and (work / "judge_guide.md").exists()

# ---- judge_merge: 합치기와 멈춤
out = tmp / "verdicts.jsonl"


def write(b: str, verdicts: list[dict]):
    (work / f"verdicts_{b}.jsonl").write_text("\n".join(json.dumps(v, ensure_ascii=False) for v in verdicts) + "\n", encoding="utf-8")


def v(pid: str, c: str = "supported", h=0, reason: str = "사유") -> dict:
    return {"packet": pid, "citation": c, "hallucination": h, "reason": reason}


def run() -> str:
    try:
        jm.main(["--work", str(work), "--packets", str(tmp / "packets.jsonl"), "--out", str(out)])
    except SystemExit:
        return "stop"
    return "ok"


write("01", [v("p001"), v("p002", "partial", 1), v("p003", "none")])
write("02", [v("p004")])
assert run() == "ok" and [json.loads(x)["packet"] for x in out.read_text(encoding="utf-8").splitlines()] == ["p001", "p002", "p003", "p004"]
out.unlink()
good = [v("p001"), v("p002"), v("p003", "none")]
for bad in (good[:2],  # 빠짐
            good + [v("p002")],  # 중복
            good + [v("p004")],  # 다른 batch 것
            [v("p001"), v("p002"), v("p003", "supported")],  # 인용이 없는 답인데 supported
            [v("p001", "none"), v("p002"), v("p003", "none")],  # 인용이 있는 답인데 none
            [v("p001", h=True), v("p002"), v("p003", "none")],  # 0·1이 아닌 값
            [v("p001", "maybe"), v("p002"), v("p003", "none")],
            [v("p001", reason=" "), v("p002"), v("p003", "none")]):
    write("01", bad)
    assert run() == "stop" and not out.exists(), bad
(work / "verdicts_01.jsonl").unlink()
assert run() == "stop"  # 파일 없음
print("ok")
