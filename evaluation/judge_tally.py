"""판정 집계 — 판정 결과(verdicts.jsonl)와 대응표(key.json)로 구성별 표를 만든다.

실행(저장소 루트):
  uv run --no-project --with openpyxl python evaluation/judge_tally.py \
      --answers <readquote.jsonl> [<다른 구성.jsonl> ...] --key <judge/key.json> --verdicts <judge/verdicts.jsonl> --out <표.xlsx>

입력
- 답변 파일: judge_pack.py에 준 것과 같은 파일. 구성 이름은 파일 이름(확장자 뺀 것).
- verdicts.jsonl: 줄마다 {packet, citation: supported|partial|unsupported|none, hallucination: 0|1, reason}. 묶음의 모든 줄이 있어야 한다.

지표(구성별)
- 답변 / 확인 불가 / 되묻기: answer_type이 answer / unknown / clarify인 줄 수
- 인용 있는 답변: citation이 none이 아닌 답변. 완전 지지: supported인 답변(부분 지지·미지지는 0)
- 인용 정확도: 완전 지지 / 인용 있는 답변 (분모 0이면 빈칸)
- 환각 답변 / 환각률: hallucination이 1인 답변 / 그 구성의 답변 줄 수 (FAQ는 75)
- 응답: 평균, P95(정렬값[min(int(n*0.95), n-1)]), 평균 첫 출력. 초 단위
- format_fail 수: trace.quotes.format_fail이 참인 줄 수. 뺀 줄 수: dropped_unverified + dropped_uncited 합. trace가 없는 줄은 0
"""
import argparse
import json
from pathlib import Path
import statistics

CITATIONS = {"supported", "partial", "unsupported", "none"}
HEAD = ["구성", "문항 수", "답변", "확인 불가", "되묻기", "인용 있는 답변", "완전 지지", "인용 정확도",
        "환각 답변", "환각률", "평균 응답(초)", "P95 응답(초)", "평균 첫 출력(초)", "format_fail 수", "뺀 줄 수"]


def load_jsonl(path: Path) -> list[dict]:
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


def load_answers(path: Path) -> list[dict]:
    return [x for x in load_jsonl(path) if not x.get("meta")]


def p95(xs: list[float]):
    if not xs:
        return None
    s = sorted(xs)
    return s[min(int(len(s) * 0.95), len(s) - 1)]


def mean(xs: list[float]):
    return statistics.fmean(xs) if xs else None


def tally_config(config: str, answers: list[dict], verdict_of: dict) -> list:
    """verdict_of: 답변 id → 판정 줄"""
    n = len(answers)
    verdicts = [verdict_of[a["id"]] for a in answers]
    cited = [v for v in verdicts if v["citation"] != "none"]
    supported = sum(v["citation"] == "supported" for v in cited)
    halluc = sum(int(v["hallucination"]) == 1 for v in verdicts)
    quotes = [((a.get("trace") or {}).get("quotes") or {}) for a in answers]
    count = lambda t: sum(a["answer_type"] == t for a in answers)  # noqa: E731
    total = [a["total_s"] for a in answers if a.get("total_s") is not None]
    first = [a["first_token_s"] for a in answers if a.get("first_token_s") is not None]
    return [config, n, count("answer"), count("unknown"), count("clarify"), len(cited), supported,
            supported / len(cited) if cited else None, halluc, halluc / n if n else None,
            mean(total), p95(total), mean(first),
            sum(bool(q.get("format_fail")) for q in quotes),
            sum((q.get("dropped_unverified") or 0) + (q.get("dropped_uncited") or 0) for q in quotes)]


def build_rows(answer_files: list[Path], key: dict, verdicts: list[dict]) -> list[list]:
    by_packet = {v["packet"]: v for v in verdicts}
    for v in verdicts:
        if v.get("citation") not in CITATIONS or int(v.get("hallucination", -1)) not in (0, 1):
            raise SystemExit(f"판정 값이 올바르지 않습니다: {v.get('packet')} (citation {v.get('citation')}, hallucination {v.get('hallucination')})")
    missing = sorted(set(key) - set(by_packet))
    if missing:
        raise SystemExit(f"판정이 빠진 묶음이 {len(missing)}개 있습니다: {missing[:5]}")
    lookup = {(k["config"], k["id"]): by_packet[p] for p, k in key.items()}

    rows = []
    for path in answer_files:
        answers = load_answers(path)
        miss = [a["id"] for a in answers if (path.stem, a["id"]) not in lookup]
        if miss:
            raise SystemExit(f"{path.name}: 대응표(key)에 없는 답변이 있습니다: {miss[:5]}")
        rows.append(tally_config(path.stem, answers, {a["id"]: lookup[(path.stem, a["id"])] for a in answers}))
    return rows


def write_xlsx(path: Path, rows: list[list]):
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "구성별"
    ws.append(HEAD)
    for r in rows:
        ws.append(r)
    wb.save(path)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--answers", nargs="+", required=True, type=Path, help="구성별 답변 jsonl")
    ap.add_argument("--key", required=True, type=Path, help="judge_pack.py가 만든 key.json")
    ap.add_argument("--verdicts", required=True, type=Path, help="판정 결과 jsonl")
    ap.add_argument("--out", required=True, type=Path, help="결과 xlsx")
    args = ap.parse_args(argv)

    key = json.loads(args.key.read_text(encoding="utf-8"))
    rows = build_rows(args.answers, key, load_jsonl(args.verdicts))
    write_xlsx(args.out, rows)
    for r in rows:
        print(" · ".join(f"{h} {'-' if v is None else round(v, 3) if isinstance(v, float) else v}" for h, v in zip(HEAD, r)))
    print(f"→ {args.out}")


if __name__ == "__main__":
    main()
