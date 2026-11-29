"""판정자들이 쓴 verdicts_NN.jsonl을 검사하고 verdicts.jsonl 하나로 합친다. 질문·답변·사유 글은 출력하지 않는다.

실행(저장소 루트):
  uv run --no-project python evaluation/judge_merge.py --work <판정자 폴더> --packets <judge/packets.jsonl> --out <judge/verdicts.jsonl>
  (대응표는 judge_split.py가 쓴 <판정자 폴더 이름>_batches.json을 부모 폴더에서 찾는다. --batches로 바꿀 수 있다)

멈추는 경우(걸린 것을 모두 적고 멈춘다. 아무것도 쓰지 않는다)
- batch의 판정 파일이 없다 · JSON이 깨졌다 · 묶음이 빠졌거나 겹쳤거나 다른 batch의 것이다
- citation이 모르는 값이다 · hallucination이 0·1(정수)이 아니다 · 사유가 비었다
- 인용 유무와 맞지 않는다: answer_type이 answer이고 본문에 [n]이 있으면 none이 아니어야 하고, 아니면 none이어야 한다
"""
import argparse
from collections import Counter
import json
from pathlib import Path
import re
import sys

VALID = {"supported", "partial", "unsupported", "none"}
CITE = re.compile(r"\[\d+\]")


def merge(work: Path, batches: dict[str, list[str]], packets: dict[str, dict]) -> tuple[dict[str, dict], list[str], list[str]]:
    """(묶음 번호 → 판정, 문제 목록, batch별 요약 줄)"""
    merged, problems, lines = {}, [], []
    for b in sorted(batches):
        want = list(batches[b])
        path = work / f"verdicts_{b}.jsonl"
        if not path.exists():
            problems.append(f"batch {b}: 파일 없음")
            continue
        got = []
        for i, line in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), 1):
            if not line.strip():
                continue
            try:
                got.append(json.loads(line))
            except json.JSONDecodeError as e:
                problems.append(f"batch {b} {i}째 줄: JSON 오류 ({e.msg})")
        ids = [v.get("packet") for v in got]
        problems += [f"batch {b}: {pid} 중복 {n}" for pid, n in Counter(ids).items() if n > 1]
        problems += [f"batch {b}: {pid} 빠짐" for pid in sorted(set(want) - set(ids))]
        problems += [f"batch {b}: {pid} 는 이 batch 것이 아님" for pid in sorted(set(map(str, ids)) - set(want))]
        for v in got:
            pid, c, h = v.get("packet"), v.get("citation"), v.get("hallucination")
            if pid not in packets:
                continue
            p = packets[pid]
            if c not in VALID:
                problems.append(f"batch {b} {pid}: citation 값 이상 ({c!r})")
            if h not in (0, 1) or isinstance(h, bool):
                problems.append(f"batch {b} {pid}: hallucination 값 이상 ({h!r})")
            cited = p["answer_type"] == "answer" and bool(CITE.search(p["answer"]))
            if cited and c == "none":
                problems.append(f"batch {b} {pid}: 인용이 있는 답인데 none")
            if not cited and c in VALID - {"none"}:
                problems.append(f"batch {b} {pid}: 인용이 없는데 {c} (answer_type={p['answer_type']})")
            if not str(v.get("reason", "")).strip():
                problems.append(f"batch {b} {pid}: 사유 없음")
            merged[pid] = {"packet": pid, "citation": c, "hallucination": h, "reason": v.get("reason", "")}
        lines.append(f"batch {b}: 기대 {len(want)} · 받은 {len(got)} · citation {dict(Counter(v.get('citation') for v in got))}"
                     f" · 환각 {sum(1 for v in got if v.get('hallucination') == 1)}")
    return merged, problems, lines


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--work", required=True, type=Path, help="판정자에게 준 폴더 (verdicts_NN.jsonl이 있는 곳)")
    ap.add_argument("--packets", required=True, type=Path)
    ap.add_argument("--out", required=True, type=Path, help="쓸 verdicts.jsonl")
    ap.add_argument("--batches", type=Path, help="대응표 (기본: <work 부모>/<work 이름>_batches.json)")
    args = ap.parse_args(argv)
    batches = json.loads((args.batches or args.work.parent / f"{args.work.name}_batches.json").read_text(encoding="utf-8"))
    packets = {p["packet"]: p for p in (json.loads(x) for x in args.packets.read_text(encoding="utf-8").splitlines() if x.strip())}
    merged, problems, lines = merge(args.work, batches, packets)
    print("\n".join(lines))
    print(f"합계 {len(merged)}/{len(packets)} · citation {dict(Counter(v['citation'] for v in merged.values()))}"
          f" · 환각 {sum(1 for v in merged.values() if v['hallucination'] == 1)}")
    if len(merged) != len(packets) and not problems:
        problems.append(f"판정 {len(merged)}개 ≠ 묶음 {len(packets)}개")
    if problems:
        print(f"문제 {len(problems)}건:")
        print("\n".join(f" - {x}" for x in problems))
        sys.exit(1)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text("\n".join(json.dumps(merged[pid], ensure_ascii=False) for pid in sorted(merged)) + "\n", encoding="utf-8")
    print(f"저장: {args.out} ({len(merged)}줄)")


if __name__ == "__main__":
    main()
