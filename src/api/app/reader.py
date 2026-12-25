"""읽을 범위 넓히기 (실험 스위치 RAG_READ=chunk|doc, 기본 chunk).

검색·재정렬로 근거 조각을 고른 뒤, doc이면 같은 문서의 이웃 조각을 글자 예산 안에서 더해 답변 모델이 문서를 더 넓게 읽게 한다.
규칙 (설계 5.2): 적중 조각은 항상 포함. 법령이 아닌 문서를 먼저 넓힌다(남은 예산에 문서 나머지가 모두 들어가면 통째로,
아니면 적중 조각의 다음 → 이전 이웃을 번갈아). 법령 조문은 앞뒤 조문 하나씩만. 법령 서식은 넓히지 않는다. 예산은 넘기지 않는다.
"""
import asyncio
import hashlib
import os
import re
from functools import lru_cache

from app import prompt, search

# 근거 전체 글자 예산 기본값 (RAG_READ_CHARS로 조정). 처음 12,000자에서는 읽기+구절 구성이 기준보다 평균 2.8초 느려(한도 +1.5초)
# 개발 묶음으로 줄였다: 6,000자·5,500자에서 +1.6초. 입력 1,000자마다 첫 글자가 약 0.3초 늦어진다 (docs/handoff/38_read_quote.md)
READ_CHARS = 4500
MAX_SEQ = 500  # 청크 ID를 만든 순번을 되살릴 때 시도할 최대 순번
NUMBER = re.compile(r"\d+", re.ASCII)
SPECIAL = re.compile(r"(annex|form)-(\d+)", re.ASCII)  # 법령 별표(annex-000400E)·서식(form-000100F) 키


def enabled() -> bool:
    return os.getenv("RAG_READ", "chunk") == "doc"


def budget() -> int:
    return int(os.getenv("RAG_READ_CHARS", READ_CHARS))


@lru_cache(maxsize=4096)
def _made_seq(version: str, doc_id: str, chunk_id: str) -> int | None:
    """청크 ID는 게시글·홈페이지 글에서 sha256('<청킹버전>|<문서>|<순번>')의 앞 24자다 (scripts/29_process_site.py).
    위치 값이 없는 청크는 이 순번을 되살려 문서 안 순서로 쓴다"""
    tail = chunk_id[len(doc_id) + 1:]
    for n in range(1, MAX_SEQ + 1):
        if hashlib.sha256(f"{version}|{doc_id}|{n}".encode("utf-8")).hexdigest()[:24] == tail:
            return n
    return None


def _article(key) -> tuple:
    """법령 조문 키를 견줄 값으로. 조문(숫자, 번호순) → 별표(annex-…, 번호순) → 서식(form-…, 번호순) → 그 밖(키 글자순).
    어떤 모양이어도 오류를 내지 않는다 (마지막 칸의 키 글자로 같은 번호끼리도 늘 같은 순서)"""
    s = str(key).strip()
    if NUMBER.fullmatch(s):
        return (0, int(s), s)
    if m := SPECIAL.match(s):
        return (1 if m.group(1) == "annex" else 2, int(m.group(2)), s)
    return (3, 0, s)


def _int(value, default: int = 0) -> int:
    """숫자로 읽을 수 없으면 default (순서값은 오류를 내면 안 된다)"""
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def order_key(chunk: dict) -> tuple:
    """문서 안 원문 순서 (같은 문서 안에서만 견준다). (종류, 값, 값, 청크 ID):
    seq(시험용) → 법령 조문 키·항 → 첨부 원문 블록·글자 위치 → 글자 위치·표 행 번호 → 쪽 번호 → ID를 만든 순번 → 그 밖"""
    cid = chunk["chunk_id"]
    loc = chunk.get("source_locator")
    loc = loc if isinstance(loc, dict) else {}
    if "seq" in chunk:
        return (0, chunk["seq"], 0, cid)
    if loc.get("article_key") is not None:
        return (1, _article(loc["article_key"]), _int(loc.get("part") or 1, 1), cid)
    refs = loc.get("source_refs")
    if refs and refs[0].get("block_index") is not None:
        return (2, refs[0]["block_index"], refs[0].get("char_start") or 0, cid)
    if loc.get("char_start") is not None:
        # 표 행 조각은 표 전체의 글자 위치를 함께 쓴다 → 같은 위치면 행 번호로
        return (3, loc["char_start"], _int(loc.get("row_start")), cid)
    if loc.get("page_number") is not None:
        return (4, loc["page_number"], 0, cid)
    n = _made_seq(chunk.get("chunking_version", ""), chunk["doc_id"], cid)
    if n is not None:
        return (5, n, 0, cid)
    return (9, 0, 0, cid)


def expand(hits: list[dict], docs: dict[str, list[dict]], budget: int, limit: int = prompt.CHUNK_CHARS) -> list[dict]:
    """근거(hits)에 같은 문서의 이웃 조각을 예산 안에서 더한다. 순수 함수.
    docs: 문서 번호 → 그 문서의 조각들 (순서 무관). 결과는 문서별로 묶고(처음 나온 순서), 문서 안은 원문 순서.
    더한 근거는 {"chunk": c, "score": 0.0, "added": True}"""
    def cost(c: dict) -> int:
        return min(len(prompt.evidence_text(c, limit)), limit)

    first: dict[str, dict] = {}  # 청크 ID → 근거 (같은 청크는 한 번만)
    order: list[str] = []  # 문서 순서 = 근거에 처음 나온 순서
    for h in hits:
        cid = h["chunk"]["chunk_id"]
        if cid not in first:
            first[cid] = h
            doc = h["chunk"]["doc_id"]
            if doc not in order:
                order.append(doc)
    left = budget - sum(cost(h["chunk"]) for h in first.values())

    chosen: dict[str, dict] = dict(first)  # 청크 ID → 결과 항목
    lines: dict[str, list[dict]] = {}  # 문서 번호 → 원문 순서로 놓은 조각 (근거 포함)
    for doc in order:
        have = {c["chunk_id"]: c for c in docs.get(doc, [])}
        have.update({cid: h["chunk"] for cid, h in first.items() if h["chunk"]["doc_id"] == doc})
        lines[doc] = sorted(have.values(), key=order_key)

    def add(c: dict) -> int:
        chosen[c["chunk_id"]] = {"chunk": c, "score": 0.0, "added": True}
        return cost(c)

    # 법령이 아닌 문서를 먼저: 나머지가 모두 들어가면 통째로, 아니면 다음 → 이전 이웃을 번갈아
    for doc in order:
        if left <= 0 or search.kind(lines[doc][0]) != "other":
            continue
        rest = [c for c in lines[doc] if c["chunk_id"] not in chosen]
        if sum(cost(c) for c in rest) <= left:
            for c in rest:
                left -= add(c)
            continue
        line = lines[doc]
        at = {c["chunk_id"]: i for i, c in enumerate(line)}
        cursors = [[at[cid], at[cid], True, True] for cid in chosen if cid in at]  # [다음 위치, 이전 위치, 다음 계속, 이전 계속]
        alive = True
        while alive:
            alive = False
            for cur in cursors:
                for step, side in ((1, 2), (-1, 3)):
                    if not cur[side]:
                        continue
                    pos = cur[0 if step == 1 else 1] + step
                    while 0 <= pos < len(line) and line[pos]["chunk_id"] in chosen:
                        pos += step  # 이미 들어간 조각은 건너뛴다
                    if not 0 <= pos < len(line) or cost(line[pos]) > left:
                        cur[side] = False  # 끝이거나 예산에 안 들어가면 그쪽은 멈춘다
                        continue
                    left -= add(line[pos])
                    cur[0 if step == 1 else 1] = pos
                    alive = True

    # 그다음 법령 조문: 적중 조문의 다음 조문 하나, 이전 조문 하나만 (예산에 들어갈 때만). 법령 서식은 넓히지 않는다
    for doc in order:
        if search.kind(lines[doc][0]) == "other":
            continue
        line = [c for c in lines[doc] if search.kind(c) == "law"]
        for i, c in enumerate(line):
            if c["chunk_id"] not in first:
                continue
            for j in (i + 1, i - 1):
                if 0 <= j < len(line) and line[j]["chunk_id"] not in chosen and cost(line[j]) <= left:
                    left -= add(line[j])

    return [chosen[c["chunk_id"]] for doc in order for c in lines[doc] if c["chunk_id"] in chosen]


async def read(hits: list[dict], question: str, limit: int | None = None) -> list[dict]:
    """근거에 같은 문서의 이웃 조각을 더해 돌려준다 (RAG_READ=doc일 때 rag_real이 부른다).
    limit: 청크당 글자 상한 (기본 RAG_CHUNK_CHARS, prompt.evidence와 같은 값)"""
    limit = limit or int(os.getenv("RAG_CHUNK_CHARS", prompt.CHUNK_CHARS))
    doc_ids = list(dict.fromkeys(h["chunk"]["doc_id"] for h in hits))
    unique = {h["chunk"]["chunk_id"]: h["chunk"] for h in hits}
    used = sum(min(len(prompt.evidence_text(c, limit)), limit) for c in unique.values())  # expand의 cost와 같은 셈
    # 근거가 이미 예산을 채웠으면 더할 자리가 없다: DB에 묻지 않는다 (결과는 같고 약 0.4초를 아낀다)
    docs = await asyncio.to_thread(search.doc_chunks, doc_ids, question) if used < budget() else {}
    return expand(hits, docs, budget(), limit)
