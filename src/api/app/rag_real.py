"""실제 RAG 조립 (RAG_MODE=real): 질문 임베딩 → Neon 검색 → Qwen 생성 → 근거·버튼 정리.

1위 점수가 UNKNOWN_THRESHOLD보다 낮으면 LLM을 부르지 않고 unknown (scripts/19_unknown_threshold.py로 측정한 값).
근거 번호 [n] = sources 순서. URL은 청크 메타데이터와 app/actions.py에서만 채운다.
"""
import asyncio
import logging
import os
import re
import time

import httpx
from pydantic import ValidationError

from app import contacts, gate, gpu, lang, picker, quotes, reader, rerank, search
from app.actions import ACTIONS, PORT_MIS
from app.prompt import (CHUNK_CHARS, NO_EVIDENCE, NO_EVIDENCE_MAX, SHORT_QUESTION, UNKNOWN_PHRASE, CitationFilter, ContactFilter, EvidenceWordFilter, Meta, MetaFilter,
                        RuleLineFilter, build_messages, evidence_text, parse_meta, quote_enabled, violations)
from app.rag import Answer
from app.schemas import Action, Option
from app.sources import chunk_to_source, form_download

K = 5
# 2026-10-02 측정: 관련 질문 1위 최소 0.594, 무관 질문 최대 0.455, 주변 주제(자료 없음) 0.42~0.52.
# 실제 사용자 표현은 예상 질문보다 점수가 낮을 수 있어 무관 쪽에 가깝게 잡는다. 주변 주제는 LLM이 unknown으로 판단
DEFAULT_THRESHOLD = 0.48
MAX_TOKENS = 1024
TEMPERATURE = 0.1  # 2026-10-02 dev 측정: 0.3과 지표 같음, 반복 실행 때 답이 더 일정
# GPU 서버(터널·관문·모델)에 닿지 않을 때. 오류 화면 대신 안내와 대표전화를 보여 준다 (GPU를 끈 시간에도 사용자가 들어온다:
# 2026-10-06 14:12·10-07 11:08 로그 88~96이 모두 ConnectError)
# 고정 문구는 질문 언어별로 app/lang.py에 있다. 아래 이름은 한국어 문구 (테스트·다른 모듈 호환)
GPU_DOWN_TEXT = lang.TEXT["gpu_down"]["ko"]
UNKNOWN_TEXT = lang.TEXT["unknown"]["ko"]

logger = logging.getLogger(__name__)


TERM = re.compile(r"[A-Za-z][A-Za-z0-9-]{1,}")  # 영문 용어·약어 (Port-MIS, DWT, TEU)


def term_match(query: str, hits: list[dict]) -> bool:
    """질문의 영문 용어가 근거에 글자 그대로 있는가. 의미 검색은 "Port-MIS가 뭐예요?"처럼 약어 하나뿐인 짧은 질문의
    점수를 낮게 매겨(0.41) 확인 불가로 끝내 버린다 → 이런 경우는 LLM이 근거를 보고 판단하게 한다"""
    evidence = " ".join(h["chunk"]["text"] + " " + h["chunk"]["title"] for h in hits).lower()
    return any(t.lower() in evidence for t in TERM.findall(query))


ASKS_DATE = re.compile(r"언제|날짜|며칠|몇\s*월|몇\s*년")
HAS_DATE = re.compile(r"\d|[월화수목금토일]요일|매주|매월|매년|평일|주말|공휴일")
DATE_NOTE = lang.TEXT["date_note"]["ko"]


def missing_date(question: str, text: str) -> bool:
    """날짜·시기를 물었는데 답에 날짜·요일·숫자가 하나도 없는가"""
    body = re.sub(r"\[\d+\]|^\s*\d+\.\s", "", text, flags=re.M)  # 근거 번호·목록 번호의 숫자는 날짜가 아니다
    return bool(ASKS_DATE.search(question)) and not HAS_DATE.search(body)


def search_query(messages, follow_up: bool = False) -> str:
    """검색용 질문: 되묻기에 대한 짧은 답이거나 이어지는 질문(follow_up)이면 앞 질문을 붙인다
    (LLM에는 prompt.effective_question으로 같은 내용을 보낸다)"""
    last = messages[-1].content.strip()
    previous = [m.content for m in messages[:-1] if m.role == "user"]
    return f"{previous[-1]}\n{last}" if (follow_up or len(last) < SHORT_QUESTION) and previous else last


ONLINE_PORT_MIS = "온라인 신청: 항만운영정보시스템(Port-MIS)"  # scripts/27 법령 서식 청크의 안내 줄
PORT_MIS_NOTE = lang.TEXT["port_mis_note"]["ko"]


def localize(actions: list[Action], language: str) -> list[Action]:
    """대표전화·Port-MIS 버튼 글을 질문 언어로. 부서·서식 이름은 공식 한국어 이름 그대로 둔다"""
    if language == "ko":
        return actions
    out = []
    for a in actions:
        if a == contacts.MAIN:
            a = a.model_copy(update={"label": lang.text("main_label", language), "note": lang.text("main_note", language)})
        elif a == PORT_MIS:
            a = a.model_copy(update={"label": lang.text("port_mis_label", language), "note": lang.text("login_needed", language)})
        out.append(a)
    return out


def online_port_mis_ref(hits: list[dict], text: str) -> int | None:
    """본문이 인용한 근거 중 Port-MIS 온라인 신청 안내가 있는 첫 근거 번호"""
    for n in dict.fromkeys(int(m) for m in re.findall(r"\[(\d+)\]", text)):
        if 1 <= n <= len(hits) and ONLINE_PORT_MIS in hits[n - 1]["chunk"]["text"]:
            return n
    return None


def build_actions(meta: Meta, hits: list[dict], text: str) -> list[Action]:
    """확인 불가: 대표전화. 되묻기: 없음.
    답변: LLM이 '작성·제출할 서식'으로 고르고 본문에도 인용한 서식 청크의 다운로드 버튼 + 고정 링크 + 인용한 문서의 담당 연락처.
    인용만으로는 서식 버튼을 만들지 않는다 (일반 설명에 서식 근거가 섞여도 버튼이 붙던 문제).
    URL은 청크 메타데이터, 전화번호는 contacts.json에서만"""
    if meta.kind == "unknown":
        return [contacts.MAIN]
    if meta.kind != "answer":
        return []
    order = [int(n) for n in re.findall(r"\[(\d+)\]", text)]
    cited = set(order)
    actions = []
    for i, h in enumerate(hits, 1):
        if i in cited and i in meta.forms:
            try:
                if a := form_download(h["chunk"], source_ref=i):
                    actions.append(a)
            except ValidationError:  # https가 아닌 원문 주소 등은 버튼을 만들지 않는다
                logger.warning("서식 버튼 생략: %s", h["chunk"]["chunk_id"])
    # 고정 링크는 근거에 그 서비스가 실제로 나올 때만 (LLM이 관련 없는 질문에 고르는 것을 막는다)
    evidence = " ".join(h["chunk"]["text"] for h in hits).lower()
    links = [ACTIONS[k][0] for k in dict.fromkeys(meta.keys) if ACTIONS[k][2] in evidence]
    # 인용한 서식에 "온라인 신청: …Port-MIS" 안내가 있으면 LLM이 고르지 않아도 Port-MIS 링크 (w01: 재정렬로 서식이 [1]이 되면 자주 빠뜨림)
    if PORT_MIS not in links and online_port_mis_ref(hits, text):
        links.append(PORT_MIS)
    cited_docs = [hits[i - 1]["chunk"]["doc_id"] for i in dict.fromkeys(order) if 1 <= i <= len(hits)]
    return actions + links + contacts.for_docs(cited_docs)


# 다른 항만만 묻는 질문 (u02 "부산항 신항 컨테이너 터미널 운영사는?"). 공식 용어사전 등에 다른 항만 이야기가 있어
# 벡터 점수·판정을 통과하지만, 이 챗봇은 여수광양항 안내만 한다. 여수·광양을 함께 말하면(비교 질문) 막지 않는다
OTHER_PORT = re.compile(r"(부산|인천|울산|평택|당진|포항|목포|군산|마산|동해|대산|제주|싱가포르|상하이|로테르담)\s*(신?항|항만|터미널|부두)")
OUR_PORT = re.compile(r"여수|광양|여천|율촌|묘도|YGPA|여수광양")


def other_port_only(question: str) -> bool:
    return bool(OTHER_PORT.search(question)) and not OUR_PORT.search(question)


async def timed(pieces, timings: dict[str, float]):
    """답변 조각은 그대로 넘기고 첫 조각까지(first_token_s)·끝까지(total_s) 걸린 시간만 적는다"""
    start = time.perf_counter()
    try:
        async for piece in pieces:
            timings.setdefault("first_token_s", round(time.perf_counter() - start, 2))
            yield piece
    finally:
        timings["total_s"] = round(time.perf_counter() - start, 2)


def answer(messages, hint: str | None = None) -> Answer:
    result = Answer(sources=[], tokens=None)
    threshold = float(os.getenv("UNKNOWN_THRESHOLD", DEFAULT_THRESHOLD))

    k = int(os.getenv("RAG_K", K))
    pools: dict[str, list[dict]] = {}  # 질문 → 재정렬할 후보 (재정렬을 켰을 때)
    language = lang.of_messages(messages, hint)  # 고정 문구·버튼 글·답변 언어 안내 (hint = 화면에서 고른 언어)

    def add_time(name: str, start: float):
        """단계 시간 누적 (이어지는 질문이면 임베딩·검색을 두 번 한다). 측정 전용 — 동작에 쓰지 않는다"""
        result.timings[name] = round(result.timings.get(name, 0) + time.perf_counter() - start, 2)

    async def find(query: str) -> list[dict]:
        """벡터 순서 근거 k개 (확인 불가 판단용). 재정렬을 켜면 후보를 넉넉히 받아 pools에 둔다"""
        start = time.perf_counter()
        vector = await gpu.embed(query)
        add_time("embed_s", start)
        start = time.perf_counter()
        try:
            if not rerank.enabled():
                return await asyncio.to_thread(search.search, vector, k, query)
            pool = await asyncio.to_thread(search.search, vector, 2 * rerank.candidates(), query, 2 * rerank.candidates())
            pools[query] = pool
            return rerank.by_vector(pool, k)
        finally:
            add_time("search_s", start)

    def weak(hits: list[dict], query: str) -> bool:
        return not hits or (max(h["score"] for h in hits) < threshold and not term_match(query, hits))

    async def tokens():
        query, follow_up = search_query(messages), False
        try:
            hits = await find(query)  # 첫 GPU 호출(임베딩). 여기서 닿지 않으면 GPU 서버가 꺼진 것
        except (httpx.TransportError, gpu.GpuError) as e:
            if isinstance(e, gpu.GpuConfigError):
                raise
            logger.warning("GPU 서버에 닿지 않음: %s: %s", type(e).__name__, e)
            result.actions = [contacts.MAIN]
            result.error = "gpu_unavailable"
            yield lang.text("gpu_down", language)
            return
        # 혼자서는 근거가 약한 질문이 앞 대화에 이어지는 말일 수 있다 ("이 사이트에서 서식을 얻을 수 없는거야?").
        # 앞 질문을 붙여 한 번 더 찾고, 그래야 근거가 잡히면 이어지는 질문으로 답한다
        if weak(hits, query) and query != (joined := search_query(messages, follow_up=True)):
            if not weak(retry := await find(joined), joined):
                query, hits, follow_up = joined, retry, True
        if weak(hits, query) or other_port_only(query):
            result.answer_type = "unknown"
            result.actions = [contacts.MAIN]
            yield lang.text("unknown", language)
            return
        if query in pools:  # 확인 불가가 아니면 근거 순서를 재정렬로 다시 정한다
            start = time.perf_counter()
            hits = await rerank.rerank(query, pools[query], k)
            add_time("rerank_s", start)

        # 읽을 범위 (RAG_READ=doc): 같은 문서의 이웃 조각을 더한다. 아래부터는 LLM이 읽는 근거(reads)로 번호·출처·버튼을 정한다
        reads = hits
        limit = int(os.getenv("RAG_CHUNK_CHARS", CHUNK_CHARS))  # LLM이 본 근거 글 길이 (prompt.evidence와 같은 값)
        result.trace["read_added"] = 0  # 읽기가 더한 조각 수 (끄거나 실패하면 0)
        if reader.enabled():
            start = time.perf_counter()
            try:
                reads = await reader.read(hits, query, limit)
                result.trace["read_added"] = sum(1 for h in reads if h.get("added"))
            except Exception as e:  # 더 읽기는 덤이다. DB 오류가 나도 고른 근거만으로 답한다 (측정에서 가려내게 기록은 남긴다)
                logger.exception("읽을 범위 넓히기 실패: %s", type(e).__name__)
                result.trace["read_error"] = type(e).__name__
            finally:
                add_time("read_s", start)
        result.trace["read_chunks"] = [h["chunk"]["chunk_id"] for h in reads]
        result.trace["read_chars"] = sum(len(evidence_text(h["chunk"], limit)) for h in reads)
        quote = quote_enabled()  # 구절 대조를 켜면 답을 모았다가 대조한 뒤 한 번에 내보낸다

        result.sources = [chunk_to_source(h["chunk"]) for h in reads]
        # 화면으로 나가기 전 거르기: 정리 줄(@@META) → 구분선 → 없는 근거 번호 → "[근거]" 이름표 → 근거에 없는 연락처
        meta, rules, cites, words, parts = MetaFilter(), RuleLineFilter(), CitationFilter(len(reads)), EvidenceWordFilter(), []
        guard = ContactFilter("\n".join(h["chunk"]["text"] for h in reads))
        temperature = float(os.getenv("RAG_TEMPERATURE", TEMPERATURE))
        shown = reads  # LLM에 보내는 근거. 줄 고르기(RAG_SELECT)를 켜면 고른 줄만 — 번호·출처·버튼은 그대로 reads로 정한다
        if picker.enabled():
            start = time.perf_counter()
            shown, result.trace["select"] = await picker.pick(messages, reads, follow_up, limit)
            add_time("select_s", start)
        stream = gpu.chat_stream(build_messages(messages, shown, follow_up, language, quote=quote), MAX_TOKENS, temperature)
        if gate.enabled():  # 점수는 넘었지만 근거가 주제를 다루지 않는지 판정. 판정이 나올 때까지 생성 조각은 모아 둔다
            async def judge() -> bool:
                start = time.perf_counter()
                try:
                    return await gate.answerable(messages, reads, follow_up)
                finally:
                    add_time("gate_s", start)
            stream = gate.hold(stream, judge)
        llm_start = time.perf_counter()  # 생성(판정과 동시)을 시작해 마지막 조각을 받을 때까지
        try:
            async for piece in stream:
                piece = piece.replace("。", ".")  # Qwen이 가끔 쓰는 중국식 마침표
                if out := guard.feed(words.feed(cites.feed(rules.feed(meta.feed(piece))))):
                    parts.append(out)
                    if not quote:
                        yield out
        except gate.Blocked:
            add_time("llm_s", llm_start)
            result.sources = []
            result.answer_type = "unknown"
            result.actions = [contacts.MAIN]
            yield lang.text("unknown", language)
            return
        add_time("llm_s", llm_start)
        rest = cites.feed(rules.feed(meta.flush()) + rules.flush()) + cites.flush()
        if out := guard.feed(words.feed(rest) + words.flush()) + guard.flush():
            parts.append(out)
            if not quote:
                yield out
        if guard.masked:
            logger.warning("근거에 없는 연락처를 가림: %d개", len(guard.masked))

        text = "".join(parts)
        parsed = parse_meta(meta.meta)
        no_evidence = len(text) <= NO_EVIDENCE_MAX and NO_EVIDENCE.search(text)
        if (UNKNOWN_PHRASE in text or no_evidence) and parsed.kind == "answer":  # 정리 줄을 잘못 적은 확인 불가 답변
            parsed = Meta("unknown")
        mapping: dict[int, int] = {}  # 구절 대조로 다시 매긴 번호 {옛 번호: 새 번호}. 비었으면 번호 그대로
        if quote:
            checked = quotes.check(text, parsed, reads, limit) if parsed.kind == "answer" else None  # 되묻기·확인 불가는 구절 없이 통과
            if checked:
                result.trace["quotes"] = {**checked.stats, "format_fail": checked.format_fail, "blocked": checked.empty}
                if checked.format_fail:
                    logger.warning("구절 대조 못 함: 정리 줄을 읽지 못해 답을 그대로 내보냄")
            if checked and checked.empty:  # 정리 줄은 읽었는데 확인된 구절이 없다 → 판정이 막았을 때와 같게
                result.sources = []
                result.answer_type = "unknown"
                result.actions = [contacts.MAIN]
                yield lang.text("unknown", language)
                return
            if checked and not checked.format_fail:
                # 버튼·안내 번호는 옛 번호 본문(filtered)과 reads로 정하고, 화면에 낼 때 mapping으로 새 번호로 바꾼다
                text, mapping = checked.filtered, checked.mapping
                result.sources = [chunk_to_source(reads[n - 1]["chunk"]) for n in mapping]  # 새 번호 순서
                yield checked.text
            elif text:
                yield text
        result.answer_type = parsed.kind
        if parsed.kind == "unknown":
            result.sources = []  # 답하지 못했으면 관련 없는 근거를 보여주지 않는다
        result.options = [Option(label=o) for o in parsed.options]
        result.actions = build_actions(parsed, reads, text)
        if mapping:
            result.actions = [a.model_copy(update={"source_ref": mapping[a.source_ref]}) if a.source_ref in mapping else a
                              for a in result.actions]
        if parsed.kind == "answer" and missing_date(query, text):
            note = lang.text("date_note", language)
            yield note  # 묻는 날짜는 없이 다른 내용(예: 절차)만 답한 경우. 지시문으로 고치면 다른 답이 흔들려 코드로 처리
            parts.append(note)
            result.actions = [*result.actions, contacts.MAIN]
        if parsed.kind == "answer" and "Port-MIS" not in text and (n := online_port_mis_ref(reads, text)):
            # 인용한 서식에 온라인 신청 안내가 있는데 본문이 빠뜨린 경우 (w01: 재정렬로 서식이 [1]이 되면 자주 빠뜨림)
            note = lang.text("port_mis_note", language).format(n=mapping.get(n, n))
            yield note
            parts.append(note)
        if found := violations(text, len(reads)):
            logger.warning("답변 규칙 위반 %s (1위 %s)", found, hits[0]["chunk"]["chunk_id"])  # 1위는 검색·재정렬 1위

    async def localized():
        async for piece in tokens():
            yield piece
        result.actions = localize(result.actions, language)

    result.tokens = timed(localized(), result.timings)
    return result
