"""판정 묶음 만들기 — 답변을 구성 이름 없이 섞어서, 판정자가 어느 구성의 답인지 모르고 보게 한다.

실행(src/api 환경):
  cd src/api && uv run python ../../evaluation/judge_pack.py \
      --answers <readquote.jsonl> [<다른 구성.jsonl> ...] --index-dir ../../data/index/<색인> \
      --out ../../evaluation/private/ygpa_faq/judge/ [--seed 20261129]

입력
- 답변 파일: src/api/faq_answers.py 결과(jsonl, 첫 줄 meta). 구성 이름은 파일 이름(확장자 뺀 것)이다.
- 색인 폴더: chunks.jsonl. 답변의 source_chunks(화면에 보인 출처, 본문 [n]과 같은 순서)를 여기서 찾는다.

출력(--out 폴더)
- packets.jsonl: 줄마다 {packet, question, answer, answer_type, evidence: [{n, title, text}]}. 순서를 섞었고 구성 이름·응답 시간·trace는 없다.
- key.json: {packet: {config, id}}. 판정이 끝난 뒤 judge_tally.py만 연다. 판정자에게 보여 주지 않는다.
근거 글은 챗봇이 실제로 읽은 것과 같게 prompt.evidence_text로 만들고, 글자 상한도 같다(RAG_CHUNK_CHARS가 있으면 그 값).
"""
import argparse
import json
import os
from pathlib import Path
import random
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src/api"))
# app.prompt를 불러올 때 DB 주소가 있어야 한다. 여기서는 DB를 쓰지 않으므로 없으면 임시 값을 둔다(.env는 읽지 않는다)
os.environ.setdefault("DATABASE_URL", f"sqlite:///{tempfile.gettempdir()}/judge_pack.db")

from app import prompt  # noqa: E402

DEFAULT_SEED = 20261129


def load_answers(path: Path) -> list[dict]:
    lines = [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]
    return [x for x in lines if not x.get("meta")]


def load_chunks(index_dir: Path) -> dict[str, dict]:
    chunks = {}
    for line in (index_dir / "chunks.jsonl").read_text(encoding="utf-8").splitlines():
        if line.strip():
            c = json.loads(line)
            chunks[c["chunk_id"]] = c
    return chunks


def build_packets(answer_files: list[Path], chunks: dict[str, dict], seed: int) -> tuple[list[dict], dict]:
    limit = int(os.getenv("RAG_CHUNK_CHARS", prompt.CHUNK_CHARS))  # prompt.evidence와 같은 상한
    items = []
    for path in answer_files:
        for a in load_answers(path):
            items.append((path.stem, a))
    items.sort(key=lambda x: (x[0], str(x[1]["id"])))  # 입력 순서와 상관없이 같은 씨앗이면 같은 결과
    random.Random(seed).shuffle(items)

    packets, key = [], {}
    for i, (config, a) in enumerate(items, 1):
        evidence = []
        for n, cid in enumerate(a.get("source_chunks") or [], 1):
            c = chunks.get(cid)
            # 색인에 없어도 번호는 그대로 둔다(본문의 [n]이 밀리지 않게)
            evidence.append({"n": n, "title": c["title"] if c else "", "text": prompt.evidence_text(c, limit) if c else "(색인에 없는 청크)"})
        packet = f"p{i:03d}"
        packets.append({"packet": packet, "question": a["question"], "answer": a["answer"],
                        "answer_type": a["answer_type"], "evidence": evidence})
        key[packet] = {"config": config, "id": a["id"]}
    return packets, key


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--answers", nargs="+", required=True, type=Path, help="구성별 답변 jsonl")
    ap.add_argument("--index-dir", required=True, type=Path, help="chunks.jsonl이 있는 색인 폴더")
    ap.add_argument("--out", required=True, type=Path, help="packets.jsonl · key.json을 쓸 폴더")
    ap.add_argument("--seed", type=int, default=DEFAULT_SEED, help=f"섞는 씨앗 (기본 {DEFAULT_SEED})")
    args = ap.parse_args(argv)

    packets, key = build_packets(args.answers, load_chunks(args.index_dir), args.seed)
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "packets.jsonl").write_text("\n".join(json.dumps(p, ensure_ascii=False) for p in packets) + "\n", encoding="utf-8")
    (args.out / "key.json").write_text(json.dumps(key, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"판정 묶음 {len(packets)}줄 → {args.out / 'packets.jsonl'} (대응표 key.json은 판정자에게 보여 주지 않는다)")


if __name__ == "__main__":
    main()
