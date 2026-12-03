"""평가 질문 세트 엑셀 → 질문 파일과 채점 키 (기준: docs/contracts/evaluation_metrics.md).

실행(저장소 루트):
  uv run --no-project --with openpyxl python evaluation/hinterland/prep.py \
      --questions <질문만.xlsx> --key <질문 세트 반영본.xlsx> --out evaluation/private/hinterland84

입력
- 질문만 엑셀: '질문' 시트, 열 ID·질문. 답을 모을 때는 이 파일에서 만든 질문만 모델에 보낸다.
- 반영본 엑셀: '질문세트' 시트. 읽는 열: ID, 유형, 질문, 정답(핵심), 채점 키워드, 근거문서, 난이도, 비고,
  신규DB 답변가능(answerable), 정답 청크 ID(필수), 대체 인정 청크 ID, 신규DB 집계 처리.
  정답(핵심)·채점 키워드 칸의 메모("원래 값: …")는 gold_orig·keywords_orig로 옮긴다(정답을 "정보 없음"으로 바꾸기 전 값).
출력 (--out 폴더, Git에 올리지 않는 evaluation/private 아래)
- faq_questions.jsonl: {id, faq_no: null, question} — src/api/faq_answers.py --dir 가 읽는 형식
- key.jsonl: 채점 키. 판정 묶음(pack.py)과 집계(tally.py)만 읽는다. 답을 만드는 쪽에는 주지 않는다.
화면에는 개수만 적는다(질문·정답 글은 출력하지 않는다).
멈추는 경우: 두 파일의 문항 ID가 다르다 · 같은 ID가 두 번 · 같은 ID의 질문 글이 두 파일에서 다르다(모델과 판정자가 다른 질문을 보게 됨)
· 처리 구분이 모르는 값이다 · 집계 문항에 정답 청크 ID가 없다 · --out이 저장소 안인데 evaluation/private 아래가 아니다
"""
import argparse
import collections
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import hset  # noqa: E402

SPLIT = re.compile(r"[|,;\n]")
ORIG = re.compile(r"원래 값:\s*(.*)", re.S)
HANDLING = hset.HANDLING


def ids(value) -> list[str]:
    return [x.strip() for x in SPLIT.split(str(value)) if x.strip()] if value else []


def main(argv=None):
    import openpyxl

    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--questions", required=True, type=Path)
    ap.add_argument("--key", required=True, type=Path)
    ap.add_argument("--out", required=True, type=Path)
    args = ap.parse_args(argv)
    hset.private_only(args.out, "질문·채점 키 폴더")

    qs = [(a, b) for a, b, *_ in list(openpyxl.load_workbook(args.questions, data_only=True)["질문"].iter_rows(values_only=True))[1:] if a]
    ws = openpyxl.load_workbook(args.key)["질문세트"]
    head = [c.value for c in ws[1]]
    key = []
    for row in ws.iter_rows(min_row=2):
        if not row[0].value:
            continue
        d = dict(zip(head, (c.value for c in row)))
        note = {h: m.group(1).strip() for h, c in zip(head, row) if c.comment and (m := ORIG.search(c.comment.text))}
        key.append({"id": d["ID"], "type": d["유형"], "question": d["질문"], "gold": d["정답(핵심)"], "keywords": d["채점 키워드"],
                    "docs": d.get("근거문서"), "level": d.get("난이도"), "note": d.get("비고"),
                    "answerable": d["신규DB 답변가능(answerable)"], "must": ids(d["정답 청크 ID(필수)"]),
                    "alt": ids(d["대체 인정 청크 ID"]), "handling": str(d["신규DB 집계 처리"] or "").strip(),
                    "gold_orig": note.get("정답(핵심)"), "keywords_orig": note.get("채점 키워드")})
    problems = [f"집계 문항인데 정답 청크 ID가 비어 있다: {k['id']}" for k in key if k["handling"] == "집계" and not k["must"]]
    problems += [f"모르는 처리 구분 {k['handling']!r}: {k['id']}" for k in key if k["handling"] not in HANDLING]
    for name, got in (("질문 파일", [a for a, _ in qs]), ("반영본", [k["id"] for k in key])):
        problems += [f"{name}에 같은 ID가 두 번: {q}" for q in sorted({q for q in got if got.count(q) > 1})]
    if {a for a, _ in qs} != {k["id"] for k in key}:
        problems.append("질문 파일과 반영본의 문항 ID가 다르다")
    asked = dict(qs)
    problems += [f"질문 글이 두 파일에서 다르다: {k['id']}" for k in key
                 if k["id"] in asked and str(asked[k["id"]]).strip() != str(k["question"]).strip()]
    if problems:
        raise SystemExit(f"문제 {len(problems)}건:\n" + "\n".join(f" - {p}" for p in problems))
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "faq_questions.jsonl").write_text(
        "".join(json.dumps({"id": a, "faq_no": None, "question": b}, ensure_ascii=False) + "\n" for a, b in qs), encoding="utf-8")
    (args.out / "key.jsonl").write_text("".join(json.dumps(k, ensure_ascii=False) + "\n" for k in key), encoding="utf-8")
    print(f"질문 {len(qs)} · 키 {len(key)} → {args.out}")
    print("처리별:", dict(collections.Counter(k["handling"] for k in key)))
    print("원래 정답이 따로 있는 문항:", sum(bool(k["gold_orig"]) for k in key))


if __name__ == "__main__":
    main()
