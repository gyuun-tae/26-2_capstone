"""개발 묶음 보고서(eval_dev.py 결과)를 판정 도구가 읽는 답변 파일로 바꾼다 — 개발 단계에서 인용 정확도·환각률을 재려는 것.

실행(저장소 루트):
  uv run --no-project python evaluation/dev_answers.py \
      --reports evaluation/reports/dev_eval_<날짜>_<이름>-*.json --out <폴더>/<구성 이름>.jsonl
그 뒤는 FAQ와 같다: judge_pack.py → judge_split.py → 판정(judge_brief.md) → judge_merge.py → judge_tally.py

입력: 한 구성을 여러 묶음으로 잰 보고서들. 색인 버전이 서로 다르면 멈춘다. 같은 id가 여러 묶음에 있으면 처음 것만 쓴다.
출력: faq_answers.py와 같은 꼴의 jsonl(첫 줄 meta). 구성 이름은 --out 파일 이름이다(judge_pack.py가 그렇게 읽는다).

근거(source_chunks)를 정하는 법
- 보고서 줄에 source_chunks가 있으면 그것(2026-11-30 뒤의 eval_dev.py).
- 없으면: 확인 불가는 빈 목록. 그 밖에는 모델이 읽은 청크(trace.read_chunks) — 구절 대조를 끈 구성은 본문 [n]이 읽은 순서와 같다.
- 구절 대조가 번호를 다시 매긴 줄(trace.quotes가 있고 format_fail이 아님)은 옛 보고서로는 근거를 알 수 없다 → 멈춘다(다시 재야 한다).
"""
import argparse
import json
from pathlib import Path


def source_chunks(row: dict) -> list[str]:
    if "source_chunks" in row:
        return list(row["source_chunks"])
    if row["answer_type"] == "unknown":
        return []
    trace = row.get("trace") or {}
    quotes = trace.get("quotes")
    if quotes and not quotes.get("format_fail"):
        raise SystemExit(f"{row['id']}: 구절 대조가 번호를 다시 매긴 답인데 보고서에 source_chunks가 없습니다. "
                         "source_chunks를 기록하는 eval_dev.py로 다시 잰 보고서를 쓰세요.")
    return list(trace.get("read_chunks") or [])


def convert(report_files: list[Path]) -> tuple[dict, list[dict], int]:
    """(머리 줄, 답변 줄들, 겹쳐서 버린 줄 수)"""
    reports = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(report_files)]
    if not reports:
        raise SystemExit("보고서가 없습니다.")
    versions = {r.get("index_version") for r in reports}
    if len(versions) != 1:
        raise SystemExit(f"보고서의 색인 버전이 서로 다릅니다: {sorted(map(str, versions))}")
    rows, seen, dup = [], set(), 0
    for report in reports:
        for row in report["rows"]:
            if row["id"] in seen:
                dup += 1
                continue
            seen.add(row["id"])
            rows.append({"id": row["id"], "question": row["question"], "answer": row["answer"], "answer_type": row["answer_type"],
                         "source_chunks": source_chunks(row), "total_s": row.get("total_s"), "first_token_s": row.get("first_token_s"),
                         "trace": row.get("trace") or {}, "group": row.get("group"), "error": None})
    head = {"meta": True, "index_version": versions.pop(), "datasets": [r.get("dataset") for r in reports],
            "run_at": min(str(r.get("run_at")) for r in reports), "reports": [p.name for p in sorted(report_files)]}
    return head, rows, dup


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--reports", nargs="+", required=True, type=Path, help="한 구성의 eval_dev.py 보고서들")
    ap.add_argument("--out", required=True, type=Path, help="쓸 답변 파일(.jsonl). 파일 이름이 구성 이름이 된다")
    args = ap.parse_args(argv)
    head, rows, dup = convert(args.reports)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text("\n".join(json.dumps(x, ensure_ascii=False) for x in [head, *rows]) + "\n", encoding="utf-8")
    types = {t: sum(r["answer_type"] == t for r in rows) for t in ("answer", "unknown", "clarify")}
    print(f"{args.out.name}: 보고서 {len(args.reports)}개 → 답변 {len(rows)}줄 (겹쳐서 버린 줄 {dup}) · {types} · 색인 {head['index_version']}")


if __name__ == "__main__":
    main()
