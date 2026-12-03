"""배후단지 평가 세트 도구가 함께 쓰는 읽기 함수 (기준: docs/contracts/evaluation_metrics.md).

채점 키(key.jsonl) 한 줄: {id, type, question, gold, keywords, note, must, alt, handling, gold_orig, keywords_orig, ...}
- handling: "집계"(정답성·검색 채점) / "정보없음으로 전환"·"함정 유지"(거부해야 하는 문항) / "집계 제외"(쓰지 않음)
답 파일은 두 형식을 받는다.
- src/api/faq_answers.py 결과(jsonl, 첫 줄 meta): id, answer, buttons, searched_chunks, read_chunks, total_s, first_token_s, error
- 다른 저장소 버전의 predictions.json(목록): qid, answer_text, retrieved_chunk_ids(모델에 넣은 청크, 순위순), timings{ttft_ms, total_ms},
  buttons(답과 함께 화면에 낸 버튼 이름 목록 — 없으면 빈 목록. 버튼이 있는 시스템은 꼭 넣는다: 판정자가 안내 키워드를 버튼에서도 찾는다)
청크 글은 색인 폴더의 chunks.jsonl 또는 sqlite(rag_chunks.payload)에서 읽는다.
"""
import hashlib
import json
from pathlib import Path
import sqlite3

SCORED, EXCLUDED = "집계", "집계 제외"
HANDLING = {SCORED, EXCLUDED, "정보없음으로 전환", "함정 유지"}
PREMISE_TYPE = "함정-오류전제"
ROOT = Path(__file__).resolve().parents[2]
PRIVATE = ROOT / "evaluation" / "private"


def private_only(path: Path, what: str):
    """질문·정답·답 원문이 들어가는 출력은, 저장소 안이라면 Git에 올라가지 않는 evaluation/private 아래여야 한다"""
    p = Path(path).resolve()
    if p.is_relative_to(ROOT) and not p.is_relative_to(PRIVATE):
        raise SystemExit(f"{what}({p})는 저장소 안이면 evaluation/private/ 아래에 둔다 (Git에 올리지 않는 곳)")


def load_jsonl(path: Path) -> list[dict]:
    return [json.loads(x) for x in Path(path).read_text(encoding="utf-8-sig").splitlines() if x.strip()]


def load_key(path: Path) -> dict[str, dict]:
    """집계 제외 문항을 뺀 채점 키 (문항 순서 유지). 키가 어긋나 분모가 조용히 바뀌지 않게, 이상하면 멈춘다"""
    rows = load_jsonl(path)
    ids = [k["id"] for k in rows]
    problems = [f"같은 id가 두 번: {q}" for q in sorted({q for q in ids if ids.count(q) > 1})]
    problems += [f"{k['id']}: 모르는 처리 구분 {k['handling']!r}" for k in rows if k["handling"] not in HANDLING]
    problems += [f"{k['id']}: 집계 문항인데 정답 청크 ID가 없다" for k in rows if k["handling"] == SCORED and not k["must"]]
    if not any(k["handling"] == SCORED for k in rows):
        problems.append("집계 문항이 하나도 없다")
    if problems:
        raise SystemExit(f"채점 키({Path(path).name})에 문제 {len(problems)}건:\n" + "\n".join(f" - {p}" for p in problems))
    return {k["id"]: k for k in rows if k["handling"] != EXCLUDED}


def file_hash(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()[:16]


def groups(key: dict[str, dict]) -> dict[str, list[str]]:
    return {"all": list(key),
            "scored": [q for q, k in key.items() if k["handling"] == SCORED],        # 답해야 하는 문항
            "refuse": [q for q, k in key.items() if k["handling"] != SCORED],        # 거부해야 하는 문항 (함정 + 전환)
            "premise": [q for q, k in key.items() if k["type"] == PREMISE_TYPE]}


def parent(chunk_id: str) -> str:
    """법령 항 단위 자식(#p1)은 부모 조문으로 본다"""
    return str(chunk_id).split("#", 1)[0]


def load_answers(path: Path) -> dict[str, dict]:
    """문항 id → {answer, buttons, searched, read, total_s, first_s}. error가 있는 줄이 있으면 멈춘다"""
    path = Path(path)
    if path.suffix == ".json":
        rows = [{"id": r["qid"], "answer": r.get("answer_text", ""), "buttons": r.get("buttons") or [], "error": None,
                 "searched_chunks": r.get("retrieved_chunk_ids") or [],
                 "total_s": (r.get("timings") or {}).get("total_ms", 0) / 1000 if (r.get("timings") or {}).get("total_ms") else None,
                 "first_token_s": (r.get("timings") or {}).get("ttft_ms", 0) / 1000 if (r.get("timings") or {}).get("ttft_ms") else None}
                for r in json.loads(path.read_text(encoding="utf-8-sig"))]
    else:
        rows = [r for r in load_jsonl(path) if not r.get("meta")]
    failed = [r["id"] for r in rows if r.get("error")]
    if failed:
        raise SystemExit(f"{path.name}: error가 있는 줄 {failed} — 지우고 다시 모은 뒤 채점한다")
    ids = [r["id"] for r in rows]
    if len(set(ids)) != len(ids):
        raise SystemExit(f"{path.name}: 같은 id가 두 번 있다")
    return {r["id"]: {"answer": r["answer"], "buttons": r.get("buttons") or [],
                      "searched": list(r.get("searched_chunks") or []), "read": list(r.get("read_chunks") or []),
                      "total_s": r.get("total_s"), "first_s": r.get("first_token_s")} for r in rows}


def load_chunks(path: Path) -> dict[str, dict]:
    """chunk_id → 청크. path: chunks.jsonl, 그 파일이 든 색인 폴더, 또는 sqlite 파일(rag_chunks 표의 payload 열)"""
    path = Path(path)
    if path.is_dir():
        path = path / "chunks.jsonl"
    if path.suffix == ".jsonl":
        return {c["chunk_id"]: c for c in load_jsonl(path)}
    con = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
    try:
        return {c["chunk_id"]: c for c in (json.loads(p) for (p,) in con.execute("SELECT payload FROM rag_chunks"))}
    finally:
        con.close()


def system_args(ap, n: int, names: str):
    ap.add_argument("--system", nargs=n, action="append", required=True, metavar=tuple(names.split()),
                    help="비교할 시스템마다 한 번씩 쓴다")
