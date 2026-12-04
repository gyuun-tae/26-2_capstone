"""카테고리별 좁힌 DB를 큰 색인에서 걸러 만든다: 그 카테고리 문서의 청크와 벡터만 남긴다.

  cd src/api && uv run python ../../evaluation/expand/build_category_db.py --out <폴더의 절대 경로> [--index-dir <색인 폴더>] [--only fees,civil,visit]
  (numpy가 있는 환경이면 어디서 돌려도 된다. --out에 상대 경로를 주면 실행한 폴더 기준이다)

입력
  category_docs.json            카테고리마다 넣을 문서 ID (docs = 누리집·첨부, laws = 법령·고시)
  <색인 폴더>/chunks.jsonl      큰 색인의 청크 (한 줄에 청크 하나)
  <색인 폴더>/vectors.npy       청크와 같은 순서의 bge-m3 벡터
출력 (<폴더>/<카테고리>/)
  chunks.jsonl, vectors.npy     걸러 낸 청크와 벡터 (같은 순서)
  그리고 카테고리마다 청크 수·문서 수를 화면에 낸다.

평가 문항이나 답은 읽지 않는다. 큰 색인(data/index/)은 Git에 없으므로 scripts의 색인 단계로 먼저 만들어야 한다.
"""
import argparse
import json
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--index-dir", type=Path)
    ap.add_argument("--only", default="")
    a = ap.parse_args()
    spec = json.loads((HERE / "category_docs.json").read_text(encoding="utf-8"))
    index = a.index_dir or REPO / "data/index" / spec["index"]
    rows = [json.loads(l) for l in (index / "chunks.jsonl").open(encoding="utf-8") if l.strip()]
    vectors = np.load(index / "vectors.npy")
    if len(rows) != len(vectors):
        raise SystemExit(f"청크 {len(rows)}개와 벡터 {len(vectors)}개의 수가 다르다")
    only = [k for k in a.only.split(",") if k]
    unknown = [k for k in only if k not in spec["categories"]]
    if unknown:
        raise SystemExit(f"모르는 카테고리 {unknown}. 쓸 수 있는 이름: {list(spec['categories'])}")
    have = {r["doc_id"] for r in rows}
    for key, cat in spec["categories"].items():
        if only and key not in only:
            continue
        docs = set(cat["docs"]) | set(cat["laws"])
        missing = sorted(docs - have)
        if missing:
            raise SystemExit(f"[{key}] 색인에 없는 문서 {missing}")
        keep = [i for i, r in enumerate(rows) if r["doc_id"] in docs]
        folder = a.out / key
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "chunks.jsonl").write_text("".join(json.dumps(rows[i], ensure_ascii=False) + "\n" for i in keep), encoding="utf-8", newline="\n")
        np.save(folder / "vectors.npy", vectors[keep])
        print(f"[{key}] {cat['name']}: 청크 {len(keep)} · 문서 {len({rows[i]['doc_id'] for i in keep})} → {folder}")


if __name__ == "__main__":
    main()
