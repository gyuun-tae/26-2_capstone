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
- 구절 막음 수: trace.quotes.blocked가 참인 줄 수(확인된 구절이 없어 확인 불가로 바꿈). 읽기 실패 수: trace.read_error가 있는 줄 수
- 뺀 문장 수 · 지운 번호 수: trace.quotes.dropped_sentences · stripped_citations 합. 없는 값은 0

멈추는 경우(잘못된 줄이 숫자에 섞이지 않게, 걸린 줄을 모두 적고 멈춘다)
- 답변 줄에 error가 있다(예: gpu_unavailable — 지우고 다시 실행한 뒤 판정한다) · 파일 이름(구성 이름)이 겹친다 · 한 파일에 같은 id가 두 번
- 구성마다 id 묶음이 다르다
- 판정 값이 잘못됐다: packet 없음, hallucination이 0·1(정수)이 아님, citation이 모르는 값, 대응표에 없는 packet, 한 packet에 판정 두 줄, 판정이 없는 packet
- 판정이 답변과 맞지 않는다: citation이 none이 아니면 answer_type이 answer이고 본문에 [n]이 있어야 하고,
  answer_type이 answer이고 본문에 [n]이 있으면 none이면 안 된다
"""
import argparse
import json
from pathlib import Path
import re
import statistics

CITATIONS = {"supported", "partial", "unsupported", "none"}
HEAD = ["구성", "문항 수", "답변", "확인 불가", "되묻기", "인용 있는 답변", "완전 지지", "인용 정확도",
        "환각 답변", "환각률", "평균 응답(초)", "P95 응답(초)", "평균 첫 출력(초)", "format_fail 수", "뺀 줄 수",
        "구절 막음 수", "읽기 실패 수", "뺀 문장 수", "지운 번호 수"]
CITE = re.compile(r"\[\d+\]")


def load_jsonl(path: Path) -> list[dict]:
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


def load_answers(path: Path) -> list[dict]:
    return [x for x in load_jsonl(path) if not x.get("meta")]


def stop(title: str, offenders: list[str]):
    raise SystemExit(f"{title} ({len(offenders)}개):\n" + "\n".join(f"  - {x}" for x in offenders))


def check_answers(answer_files: list[Path]) -> dict[str, list[dict]]:
    """답변 파일을 읽고 판정·집계에 쓸 수 있는지 본다. 반환: 구성 이름(파일 이름) → 답변 줄"""
    stems = [p.stem for p in answer_files]
    if dup := sorted({s for s in stems if stems.count(s) > 1}):
        stop("파일 이름(구성 이름)이 겹칩니다", dup)
    by_config, bad = {}, []
    for path in answer_files:
        answers = load_answers(path)
        ids = [str(a.get("id")) for a in answers]
        bad += [f"{path.name}: id {i}가 두 번 있습니다" for i in sorted({i for i in ids if ids.count(i) > 1})]
        bad += [f"{path.name}: {a.get('id')} error={a['error']} (이 줄을 지우고 다시 실행한 뒤 판정하세요)" for a in answers if a.get("error")]
        by_config[path.stem] = answers
    if bad:
        stop("답변 파일에 쓸 수 없는 줄이 있습니다", bad)
    return by_config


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
    halluc = sum(v["hallucination"] == 1 for v in verdicts)
    traces = [a.get("trace") or {} for a in answers]
    quotes = [t.get("quotes") or {} for t in traces]
    count = lambda t: sum(a["answer_type"] == t for a in answers)  # noqa: E731
    total = [a["total_s"] for a in answers if a.get("total_s") is not None]
    first = [a["first_token_s"] for a in answers if a.get("first_token_s") is not None]
    return [config, n, count("answer"), count("unknown"), count("clarify"), len(cited), supported,
            supported / len(cited) if cited else None, halluc, halluc / n if n else None,
            mean(total), p95(total), mean(first),
            sum(bool(q.get("format_fail")) for q in quotes),
            sum((q.get("dropped_unverified") or 0) + (q.get("dropped_uncited") or 0) for q in quotes),
            sum(bool(q.get("blocked")) for q in quotes), sum(bool(t.get("read_error")) for t in traces),
            sum(q.get("dropped_sentences") or 0 for q in quotes), sum(q.get("stripped_citations") or 0 for q in quotes)]


def check_verdicts(verdicts: list[dict], key: dict) -> dict[str, dict]:
    """판정 줄 값을 본다. 반환: packet → 판정"""
    bad, by_packet = [], {}
    for n, v in enumerate(verdicts, 1):
        p = v.get("packet")
        h = v.get("hallucination")
        if not p:
            bad.append(f"{n}번째 줄: packet이 없습니다")
            continue
        if p in by_packet:
            bad.append(f"{p}: 판정이 두 줄 있습니다")
        if p not in key:
            bad.append(f"{p}: 대응표(key)에 없는 packet입니다")
        if v.get("citation") not in CITATIONS:
            bad.append(f"{p}: citation {v.get('citation')!r}는 {sorted(CITATIONS)} 중 하나여야 합니다")
        if type(h) is not int or h not in (0, 1):  # "1"·null·true도 받지 않는다
            bad.append(f"{p}: hallucination {h!r}는 0 또는 1(정수)이어야 합니다")
        by_packet.setdefault(p, v)
    bad += [f"{p}: 판정이 없습니다" for p in sorted(set(key) - set(by_packet))]
    if bad:
        stop("판정 값이 올바르지 않습니다", bad)
    return by_packet


def build_rows(answer_files: list[Path], key: dict, verdicts: list[dict]) -> list[list]:
    by_config = check_answers(answer_files)
    id_sets = {c: {str(a["id"]) for a in answers} for c, answers in by_config.items()}
    union = set().union(*id_sets.values())
    if diff := [f"{c}: 없는 id {sorted(union - ids)}" for c, ids in id_sets.items() if ids != union]:
        stop("구성마다 id 묶음이 다릅니다 (같은 문항끼리만 견줄 수 있다)", diff)
    by_packet = check_verdicts(verdicts, key)
    lookup = {(k["config"], str(k["id"])): (p, by_packet[p]) for p, k in key.items()}

    rows, bad = [], []
    for config, answers in by_config.items():
        miss = [a["id"] for a in answers if (config, str(a["id"])) not in lookup]
        if miss:
            raise SystemExit(f"{config}: 대응표(key)에 없는 답변이 있습니다: {miss[:5]}")
        for a in answers:
            p, v = lookup[(config, str(a["id"]))]
            cites = a.get("answer_type") == "answer" and bool(CITE.search(a.get("answer") or ""))
            if v["citation"] != "none" and not cites:
                bad.append(f"{p}: citation {v['citation']}인데 답변이 인용 있는 answer가 아닙니다 (answer_type {a.get('answer_type')})")
            elif v["citation"] == "none" and cites:
                bad.append(f"{p}: 인용 있는 answer인데 citation이 none입니다")
        rows.append(tally_config(config, answers, {a["id"]: lookup[(config, str(a["id"]))][1] for a in answers}))
    if bad:
        stop("판정이 답변과 맞지 않습니다", bad)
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
