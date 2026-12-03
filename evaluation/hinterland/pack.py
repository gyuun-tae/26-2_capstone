"""채점 묶음 만들기 — 여러 시스템의 답을 이름 없이 섞어, 판정자가 어느 시스템의 답인지 모르고 하나씩 채점하게 한다.

실행(저장소 루트):
  uv run --no-project python evaluation/hinterland/pack.py --key evaluation/private/<세트>/key.jsonl \
      --system <이름> <답 파일> <청크 출처> [--system ...] \
      --out evaluation/private/<세트>/<새 판정 폴더> --keyfile evaluation/private/<세트>/<대응표.json> [--batch 16]

입력
- 채점 키: prep.py가 만든 key.jsonl
- 시스템마다: 이름, 답 파일(faq_answers.py의 jsonl 또는 predictions.json), 그 답을 만든 색인의 청크 출처
  (chunks.jsonl·색인 폴더·sqlite). 시스템마다 색인이 달라도 된다 — 근거 글은 그 시스템의 색인에서 찾는다.
출력
- <out>/batch_NN.jsonl: 한 줄 = 답 하나. {item, 유형, 질문, 정답, 채점 키워드, 비고, [원래 정답, 원래 채점 키워드], 검색된 근거, 답}
- <out>/judge_guide.md: 채점 지침 사본
- 대응표(--keyfile): {"seed", "inputs": {"key": 지문, "systems": {이름: 답 파일 지문}}, "items": {item: {id, systems}},
  "batches": {NN: [item, ...]}, "batch_hash": {NN: 묶음 파일 지문}}. 집계(tally.py)만 연다.

규칙
- 근거 = 그 답을 만들 때 모델이 읽은 청크(read_chunks가 있으면 그것, 없으면 검색 상위 searched_chunks). 글은 EVIDENCE_CHARS자에서 자르고
  잘랐으면 끝에 "(뒤가 잘림)"을 붙인다.
- 같은 문항에 답 글·버튼·근거가 모두 같은 시스템들은 한 번만 채점하고 판정을 함께 쓴다(같은 답에 다른 점수가 나오지 않게).
- 답의 순서를 섞는다. 씨앗은 실행마다 새로 뽑아 대응표에만 적는다(줄 번호로 시스템을 되짚지 못하게). --seed는 시험할 때만 준다.

멈추는 경우
- --out 폴더에 이미 묶음·판정 파일이 있다 (옛 판정이 새 묶음의 다른 답에 붙지 않게, 묶음은 늘 새 폴더에 만든다)
- 대응표 파일이 이미 있다 (덮어쓰면 옛 묶음의 판정을 다시 집계할 수 없다. 묶음마다 새 이름으로 만든다)
- 대응표가 --out 안에 있다 · --out이나 대응표가 저장소 안인데 evaluation/private 아래가 아니다
- 답이 없는 문항이 있다 · 시스템 이름이 겹친다
- 답 파일의 청크가 그 시스템의 청크 출처에 없다 (출처를 잘못 준 것. 일부가 정말 없는 색인이면 --allow-missing)
"""
import argparse
import json
from pathlib import Path
import random
import secrets
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import hset  # noqa: E402

EVIDENCE_CHARS = 3000
CUT, NOT_FOUND = " (뒤가 잘림)", "(글을 찾지 못함)"


def evidence(row: dict, chunks: dict[str, dict]) -> tuple[list[dict], list[str]]:
    out, missing, seen = [], [], set()
    for cid in row["read"] or row["searched"]:
        if cid in seen:
            continue
        seen.add(cid)
        c = chunks.get(cid) or chunks.get(hset.parent(cid))
        if c is None:
            missing.append(cid)
            out.append({"문서": cid, "글": NOT_FOUND})
            continue
        titles = c.get("section_titles") or []
        text = c["text"]
        out.append({"문서": f"{c['doc_id']} {c['title']}" + (" · " + " > ".join(titles) if titles else ""),
                    "글": text if len(text) <= EVIDENCE_CHARS else text[:EVIDENCE_CHARS] + CUT})
    return out, missing


def build(key: dict[str, dict], systems: list[tuple[str, dict, dict]], seed: int, allow_missing: bool = False) -> tuple[list[dict], dict]:
    """(묶음 줄 목록, {item: {id, systems}})"""
    merged, problems = {}, []
    for name, answers, chunks in systems:
        lost = [q for q in key if q not in answers]
        if lost:
            raise SystemExit(f"{name}: 답이 없는 문항 {lost}")
        missing = []
        for q in key:
            row = answers[q]
            ev, miss = evidence(row, chunks)
            missing += miss
            answer = row["answer"] + ("\n[버튼] " + " / ".join(row["buttons"]) if row["buttons"] else "")
            same = (q, answer, json.dumps(ev, ensure_ascii=False, sort_keys=True))
            merged.setdefault(same, {"id": q, "answer": answer, "evidence": ev, "systems": []})["systems"].append(name)
        if missing:
            problems.append(f"{name}: 청크 출처에 없는 청크 {len(set(missing))}개 (예: {sorted(set(missing))[0]})")
    if problems and not allow_missing:
        raise SystemExit("\n".join(problems) + "\n청크 출처가 그 답을 만든 색인이 맞는지 확인한다. 정말 없는 청크면 --allow-missing"
                         f" (근거 자리에 '{NOT_FOUND}'이 들어가 근거 없는 내용이 늘어난다)")
    for p in problems:
        print("경고:", p)
    units = sorted(merged.values(), key=lambda u: (u["id"], u["systems"]))
    random.Random(seed).shuffle(units)
    lines, items = [], {}
    for i, u in enumerate(units, 1):
        k, item = key[u["id"]], f"i{i:03d}"
        line = {"item": item, "유형": k["type"], "질문": k["question"], "정답": k["gold"], "채점 키워드": k["keywords"], "비고": k.get("note")}
        if k.get("gold_orig") or k.get("keywords_orig"):
            line |= {"원래 정답": k.get("gold_orig"), "원래 채점 키워드": k.get("keywords_orig")}
        lines.append(line | {"검색된 근거": u["evidence"], "답": u["answer"]})
        items[item] = {"id": u["id"], "systems": u["systems"]}
    return lines, items


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--key", required=True, type=Path)
    hset.system_args(ap, 3, "이름 답파일 청크출처")
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--keyfile", required=True, type=Path)
    ap.add_argument("--batch", type=int, default=16, help="묶음 하나의 답 수 (기본 16)")
    ap.add_argument("--seed", type=int, help="섞는 씨앗. 주지 않으면 실행마다 새로 뽑는다 (시험할 때만 준다)")
    ap.add_argument("--allow-missing", action="store_true", help="청크 출처에 없는 청크가 있어도 진행한다")
    args = ap.parse_args(argv)
    hset.private_only(args.out, "판정 폴더")
    hset.private_only(args.keyfile, "대응표")
    if args.out.resolve() in args.keyfile.resolve().parents:
        raise SystemExit("대응표(--keyfile)는 판정자에게 주는 폴더(--out) 밖에 둔다")
    if args.keyfile.exists():
        raise SystemExit(f"대응표 {args.keyfile}가 이미 있다. 덮어쓰면 옛 묶음의 판정을 집계할 수 없으니 새 이름으로 만든다")
    old = sorted(p.name for pat in ("batch_*.jsonl", "verdicts_*.jsonl") for p in args.out.glob(pat))
    if old:
        raise SystemExit(f"{args.out}에 이미 묶음·판정 파일이 있다 ({old[0]} 등 {len(old)}개). 묶음은 새 폴더에 만든다")
    names = [s[0] for s in args.system]
    if len(set(names)) != len(names):
        raise SystemExit("시스템 이름이 겹친다")

    key = hset.load_key(args.key)
    systems = [(name, hset.load_answers(Path(a)), hset.load_chunks(Path(c))) for name, a, c in args.system]
    seed = args.seed if args.seed is not None else secrets.randbits(63)
    lines, items = build(key, systems, seed, args.allow_missing)
    args.out.mkdir(parents=True, exist_ok=True)
    args.keyfile.parent.mkdir(parents=True, exist_ok=True)
    batches, hashes = {}, {}
    for n, start in enumerate(range(0, len(lines), args.batch), 1):
        part = lines[start:start + args.batch]
        text = "".join(json.dumps(x, ensure_ascii=False) + "\n" for x in part)
        path = args.out / f"batch_{n:02d}.jsonl"
        path.write_text(text, encoding="utf-8", newline="\n")
        batches[f"{n:02d}"], hashes[f"{n:02d}"] = [x["item"] for x in part], hset.file_hash(path)
        print(f"batch_{n:02d}: 답 {len(part)}개 · {len(text):,}자")
    (args.out / "judge_guide.md").write_text((Path(__file__).resolve().parent / "judge_guide.md").read_text(encoding="utf-8"), encoding="utf-8")
    inputs = {"key": hset.file_hash(args.key), "systems": {name: hset.file_hash(Path(a)) for name, a, _ in args.system}}
    args.keyfile.write_text(json.dumps({"seed": seed, "inputs": inputs, "items": items, "batches": batches, "batch_hash": hashes},
                                       ensure_ascii=False, indent=1), encoding="utf-8")
    total = len(key) * len(systems)
    print(f"시스템 {len(systems)} × 문항 {len(key)} = 답 {total}개 → 채점할 답 {len(lines)}개 (같은 답 {total - len(lines)}개는 한 번만)"
          f" · 대응표 {args.keyfile} (판정자에게 주지 않는다)")


if __name__ == "__main__":
    main()
