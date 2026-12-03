"""FAQ 최종 평가용: 질문을 V1·V2 설정으로 실제 RAG에 넣고 답변만 모은다. 채점하지 않고 정답도 읽지 않는다.

실행: uv run python faq_answers.py --version v1|v2|base|read|quote|readquote|base_nogate|select[--index <색인>] [--only F01,F02] [--dir <평가 세트 폴더>]
입력: evaluation/private/ygpa_faq/faq_questions.jsonl (FAQ CSV의 질문 열만 뽑은 것)
결과: evaluation/private/ygpa_faq/answers_<버전>_<날짜>.jsonl — 한 줄씩 바로 추가하고, 다시 실행하면 이미 있는 id는 건너뛴다.
이어서 실행할 때는 첫 줄(meta)의 색인·설정이 이번 실행과 같아야 한다(다르면 멈춘다). 끝에 error가 있는 줄을 알려 준다 —
그 줄은 지우고 다시 실행한 뒤에 판정한다.
FAQ는 Git·색인 밖(evaluation/private, docs/contracts/evaluation_boundary.md)에만 둔다. 대화 로그는 남기지 않는다.
--dir: 다른 평가 세트 폴더(같은 형식의 faq_questions.jsonl이 있는 곳, 예: evaluation/private/hinterland84)의 질문으로 돌리고 결과도 그 폴더에 쓴다
(배후단지 평가 세트: docs/contracts/evaluation_metrics.md).

채점은 evaluation/score_faq.py로 평가팀이 한다(골든셋은 평가팀만 보관). 채점용으로 청크 ID도 남긴다.

버전 (색인은 기본값 = 실서비스 색인, 11/2 수집분은 c8f1fc61affe):
- v1 = 홈페이지 청크만: 법령 조문·법령 서식 상한 0, 재정렬·판정 끔
- v2 = 실서비스 그대로: 법령 + 재정렬 + 판정 (10/14~)
- base·read·quote·readquote = 읽기(RAG_READ chunk|doc) × 구절 확인(RAG_QUOTE off|on) 네 가지 비교 구성
- base_nogate = base에서 판정만 끈 선택 구성
- select = base에 줄 고르기(RAG_SELECT=on)를 켠 구성 (가설 4, docs/handoff/39_dev_judge.md)
- base_gs·quote_gs = base·quote에 관문 대상·항목 지시문(RAG_GATE_RULE=strict)을 켠 구성 (배후단지 평가 개발 반)
"""
import argparse
import asyncio
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
import time

INDEX = "bge-m3-dense-7747f421d88d"  # 기본값. --index로 바꿈
BASE = {"RAG_RERANK": "on", "RAG_GATE": "on", "RAG_LAW_NOTE": "off", "RAG_DEF_SCOPE": "off"}  # 읽기·구절 구성의 공통값
VERSIONS = {
    "v1": {"RAG_MAX_LAW": "0", "RAG_MAX_FORM": "0", "RAG_RERANK": "off", "RAG_GATE": "off"},
    "v2": {"RAG_RERANK": "on", "RAG_GATE": "on"},
    # 읽기·구절 비교용 구성. 환경에 남은 값이 섞이지 않게 RAG_READ·RAG_QUOTE를 늘 명시한다
    "base": {**BASE, "RAG_READ": "chunk", "RAG_QUOTE": "off"},
    "read": {**BASE, "RAG_READ": "doc", "RAG_QUOTE": "off"},
    "quote": {**BASE, "RAG_READ": "chunk", "RAG_QUOTE": "on"},
    "readquote": {**BASE, "RAG_READ": "doc", "RAG_QUOTE": "on"},
    "base_nogate": {**BASE, "RAG_READ": "chunk", "RAG_QUOTE": "off", "RAG_GATE": "off"},  # 팀 숫자와 잇기 위한 선택 구성
    "select": {**BASE, "RAG_READ": "chunk", "RAG_QUOTE": "off", "RAG_SELECT": "on"},  # 줄 고르기 (가설 4)
    # 관문이 대상·항목까지 본다 (RAG_GATE_RULE=strict, 배후단지 평가 개발 반에서 시험)
    "base_gs": {**BASE, "RAG_READ": "chunk", "RAG_QUOTE": "off", "RAG_GATE_RULE": "strict"},
    "quote_gs": {**BASE, "RAG_READ": "chunk", "RAG_QUOTE": "on", "RAG_GATE_RULE": "strict"},
}
ROOT = Path(__file__).resolve().parents[2]
FAQ = ROOT / "evaluation/private/ygpa_faq"


async def run_one(item: dict) -> dict:
    from app import rag_real, rerank, search
    from app.schemas import Message

    hits = []
    original, original_rerank = search.search, rerank.rerank
    k = int(os.getenv("RAG_K", rag_real.K))

    # 조립 코드가 실제로 쓴 근거를 기록 (eval_dev.py와 같은 방식: unknown이면 sources가 비므로)
    def recording(vector, n, question="", max_law=None):
        found = original(vector, n, question, max_law)
        hits[:] = found if max_law is None else rerank.by_vector(found, k)
        return found

    async def recording_rerank(query, pool, n):
        hits[:] = await original_rerank(query, pool, n)
        return list(hits)

    search.search, rerank.rerank = recording, recording_rerank
    try:
        start, first, pieces = time.perf_counter(), None, []
        result = rag_real.answer([Message(role="user", content=item["question"])])
        async for piece in result.tokens:
            first = first or time.perf_counter() - start
            pieces.append(piece)
        total = time.perf_counter() - start
    finally:
        search.search, rerank.rerank = original, original_rerank

    return {"id": item["id"], "faq_no": item["faq_no"], "question": item["question"],
            "answer_type": result.answer_type, "error": result.error, "answer": "".join(pieces).strip(),
            "sources": [f"[{i}] {s.doc_id} {s.title}" + (f" · {s.locator}" if s.locator else "")
                        for i, s in enumerate(result.sources, 1)],
            "searched": [f"{h['chunk']['doc_id']} {h['chunk']['title']} ({h['score']:.3f})" for h in hits],
            "source_chunks": [s.chunk_id for s in result.sources],
            "searched_chunks": [h["chunk"]["chunk_id"] for h in hits],
            "read_chunks": result.trace.get("read_chunks", []),  # 모델이 실제로 읽은 청크 (문서 읽기면 searched보다 넓다)
            "buttons": [f"{a.type}: {a.label}" for a in result.actions], "options": [o.label for o in result.options],
            "first_token_s": round(first or total, 2), "total_s": round(total, 2), "timings": result.timings,
            "trace": result.trace}


async def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--version", choices=VERSIONS, required=True)
    ap.add_argument("--only", help="쉼표로 구분한 id만 실행")
    ap.add_argument("--index", default=INDEX, help="색인 버전 (기본: 실서비스)")
    ap.add_argument("--date", default=f"{datetime.now():%Y%m%d}", help="이어서 실행할 결과 파일 날짜")
    ap.add_argument("--dir", type=Path, default=FAQ, help="평가 세트 폴더 (기본: FAQ). faq_questions.jsonl을 읽고 결과를 쓴다")
    args = ap.parse_args()

    # .env보다 먼저 정해 둔다 (try_real은 setdefault라 이미 있는 값은 덮지 않는다)
    os.environ |= {"INDEX_VERSION": args.index, **VERSIONS[args.version]}
    import try_real  # noqa: F401  (.env를 읽고 앱 모듈을 불러온다)

    folder = args.dir.resolve()
    items = [json.loads(line) for line in (folder / "faq_questions.jsonl").read_text(encoding="utf-8").splitlines()]
    if args.only:
        items = [i for i in items if i["id"] in args.only.split(",")]
    out = folder / f"answers_{args.version}_{args.date}.jsonl"
    done = set()
    env = effective_env(args.version)
    if out.exists():
        lines = [json.loads(line) for line in out.read_text(encoding="utf-8").splitlines() if line.strip()]
        head = next((x for x in lines if x.get("meta")), {})
        check_resume(out, head, args.index, env)
        done = {x.get("id") for x in lines if not x.get("meta")}
    else:
        commit = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True, cwd=ROOT).stdout.strip()
        meta = {"meta": True, "version": args.version, "index_version": args.index, "env": env,
                "commit": commit, "run_at": datetime.now(timezone.utc).isoformat()}
        out.write_text(json.dumps(meta, ensure_ascii=False) + "\n", encoding="utf-8")

    for item in items:
        if item["id"] in done:
            continue
        r = await run_one(item)
        with out.open("a", encoding="utf-8") as f:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
        print(f"{r['id']} {r['answer_type']:<7} 첫 {r['first_token_s']}초 전체 {r['total_s']}초"
              + (f" 오류 {r['error']}" if r["error"] else "") + f" | {r['question']}", flush=True)
    print("저장:", out.relative_to(ROOT) if out.is_relative_to(ROOT) else out)
    rows = [json.loads(line) for line in out.read_text(encoding="utf-8").splitlines() if line.strip()]
    failed = [x["id"] for x in rows if not x.get("meta") and x.get("error")]
    if failed:
        print(f"오류(error)가 있는 줄 {len(failed)}개: {', '.join(map(str, failed))} — 판정 전에 이 줄을 파일에서 지우고 다시 실행하세요.")


def effective_env(version: str) -> dict:
    """결과 머리에 남길 설정: 구성 값 + 실제로 쓰는 글자 예산·청크 상한·근거 수 (기본값이면 기본값을 적는다)"""
    from app import prompt, rag_real, reader

    return {**VERSIONS[version],
            "RAG_READ_CHARS": os.getenv("RAG_READ_CHARS", str(reader.READ_CHARS)),
            "RAG_CHUNK_CHARS": os.getenv("RAG_CHUNK_CHARS", str(prompt.CHUNK_CHARS)),
            "RAG_K": os.getenv("RAG_K", str(rag_real.K))}


def check_resume(out: Path, head: dict, index: str, env: dict):
    """이어서 실행: 이미 있는 파일의 색인·설정이 이번 실행과 다르면 멈춘다 (잘못된 색인으로 만든 줄을 건너뛰지 않게)"""
    if head.get("index_version") != index or head.get("env") != env:
        raise SystemExit(f"{out.name}의 첫 줄 설정이 이번 실행과 다릅니다.\n"
                         f"  파일: 색인 {head.get('index_version')}, 설정 {head.get('env')}\n"
                         f"  이번: 색인 {index}, 설정 {env}\n"
                         "같은 설정으로 다시 실행하거나, --date로 다른 파일 이름을 쓰거나, 이 파일을 옮긴 뒤 실행하세요.")


if __name__ == "__main__":
    asyncio.run(main())
