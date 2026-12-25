"""줄 고르기 (실험 스위치 RAG_SELECT=on, 기본 off): 답을 쓰기 전에 LLM이 근거에서 답에 쓸 줄을 번호로 고르고,
답은 고른 줄만 보고 쓴다.

까닭: 개발 묶음 환각의 가장 큰 유형이 "일부에만 해당하는 내용을 전부처럼 씀"과 "다른 대상의 내용을 가져옴"인데, 지시문으로는
줄지 않았다 (docs/handoff/39_dev_judge.md). 근거 5개(약 4,900자)를 통째로 주지 않고 답에 쓸 줄과 그 줄에 붙은 조건 줄만 주면
다른 대상의 글이 눈앞에서 사라지고 조건이 답 바로 옆에 남는다 — 는 가설.
구절을 글자로 옮겨 적게 하면 30%가 글자 그대로가 아니었다(구절 대조). 그래서 줄 번호만 적게 한다: 짧아서 빠르고, 틀리게 옮길 수가 없다.

고른 줄 앞뒤로 PAD줄을 더 넣는다 (근거 글은 줄이 짧아 한 문장이 여러 줄에 걸친다 — 평균 36자).
조각의 첫 줄(조문 제목·표 머리)과 이용 제한 공지(※) 줄은 고르지 않아도 넣는다.
근거 번호 [n]은 그대로다: 출처·버튼·번호 거르기는 원래 근거(reads)로 한다. 바뀌는 것은 LLM에 보내는 근거 글뿐이다.
고르기가 실패하거나(시간 초과·형식) 아무 줄도 고르지 않으면 근거 전체로 답한다 (고르기 때문에 답이 막히지 않게).

2026-11-30 개발 묶음 측정: 효과 없음 (환각 30 → 26, 같은 문항끼리 사라짐 17 · 새로 생김 13, p=0.59. 평균 응답 +0.55초) → 기본 off,
켜지 않는다. 측정을 되풀이할 수 있게 남겨 둔다 (docs/handoff/39_dev_judge.md 「넷째 측정」).
FAQ 75문항으로도 한 번 쟀다: 환각 21 → 19 (사라짐 10 · 새로 생김 8, p=0.81), 평균 응답 +0.74초 — 같은 결론.

환경변수: RAG_SELECT(on/off), RAG_SELECT_MODEL(기본 답변 모델), RAG_SELECT_PAD(기본 1). 조립은 app/rag_real.py
"""
import asyncio
import json
import logging
import os
import re

from app import gpu
from app.prompt import NOTICE_WORDS, effective_question, evidence_head, evidence_text

TIMEOUT = 8.0  # 초
MAX_TOKENS = 120  # {"1": "3~9, 12", "2": "7~8"} 꼴. 근거 5개에 범위 몇 개씩
PAD = 1
GAP = "(…)"  # 고른 줄 사이에 건너뛴 자리 표시

SYSTEM = """당신은 [질문]에 답하는 데 필요한 [근거]의 줄을 고릅니다. 질문에 답하지 말고 줄 번호만 고릅니다.
- 근거의 줄마다 앞에 "근거 번호-줄 번호|"가 붙어 있습니다 (예: "2-7|"은 근거 [2]의 7번째 줄).
- 답에 쓸 내용이 있는 줄을 모두 고릅니다. 이어지는 줄은 범위로 적습니다.
- 그 내용에 붙은 조건·예외·단서·기한이 적힌 줄("다만 ~", "~인 경우에만", "~은 제외", 괄호 안 단서), 표라면 어느 지역·시설·종류의 값인지 적힌 머리줄·구분 줄도 함께 고릅니다.
- 질문이 묻는 대상이 아닌 다른 대상(다른 시설·업무·항만)의 줄은 고르지 않습니다.
출력은 JSON 한 줄만 씁니다. 키는 근거 번호, 값은 줄 번호(이어지면 ~로 범위): {"1": "3~9, 12", "2": "7~8"}
답에 쓸 줄이 없으면 {}"""

logger = logging.getLogger(__name__)
_RANGE = re.compile(r"(\d+)\s*(?:[-~]\s*(\d+))?")


def enabled() -> bool:
    return os.getenv("RAG_SELECT", "off").lower() in ("on", "1", "true")


def lines_of(chunk: dict, limit: int) -> list[str]:
    """LLM이 보는 근거 글(prompt.evidence_text)의 빈 줄 아닌 줄들"""
    return [line.strip() for line in evidence_text(chunk, limit).split("\n") if line.strip()]


def build(messages, hits: list[dict], follow_up: bool, limit: int) -> list[dict]:
    blocks = []
    for n, h in enumerate(hits, 1):
        body = "\n".join(f"{n}-{i}| {line}" for i, line in enumerate(lines_of(h["chunk"], limit), 1))
        blocks.append(f"[{n}] {evidence_head(h['chunk'], evidence_text(h['chunk'], limit))}\n{body}")
    asked = effective_question(messages, follow_up)
    return [{"role": "system", "content": SYSTEM},
            {"role": "user", "content": "[근거]\n" + "\n\n".join(blocks) + f"\n\n[질문]\n{asked}\n\n고른 줄(JSON):"}]


def parse(text: str, counts: list[int]) -> dict[int, set[int]] | None:
    """{근거 번호: 줄 번호들}. 읽지 못하면 None. 없는 근거·줄 번호는 버린다"""
    found = re.search(r"\{.*\}", text, re.S)
    try:
        data = json.loads(found.group(0)) if found else None
    except json.JSONDecodeError:
        data = None
    if not isinstance(data, dict):
        # 줄 번호를 길게 늘어놓다 MAX_TOKENS에서 잘린 경우: 읽히는 "근거": "줄들" 쌍만 살린다. 잘린 마지막 항목은 버린다
        pairs = re.findall(r'"(\d+)"\s*:\s*"([^"]*)("?)', text)
        if not pairs:
            return None
        data = {k: v if closed else v.rpartition(",")[0] for k, v, closed in pairs}
    picked: dict[int, set[int]] = {}
    for key, value in data.items():
        digits = re.sub(r"\D", "", str(key))
        n = int(digits) if digits else 0
        if not 1 <= n <= len(counts):
            continue
        spans = ", ".join(map(str, value)) if isinstance(value, list) else str(value)
        if "~" in spans or re.fullmatch(rf"\s*{n}-\d+(\s*,\s*{n}-\d+)*\s*", spans):
            spans = re.sub(rf"(?<!\d){n}-(?=\d)", "", spans)  # 줄 머리 "2-7"을 그대로 옮겨 적은 경우 ("2-7~2-9", "2-7, 2-8")
        for a, b in _RANGE.findall(spans):
            lo, hi = int(a), int(b or a)
            if hi - lo > 400:
                continue
            picked.setdefault(n, set()).update(i for i in range(min(lo, hi), max(lo, hi) + 1) if 1 <= i <= counts[n - 1])
    return {n: s for n, s in picked.items() if s}


def narrow(hits: list[dict], picked: dict[int, set[int]], limit: int, pad: int = PAD) -> list[dict]:
    """근거 글을 고른 줄(+앞뒤 pad줄, 첫 줄, 공지 줄)로 줄인 사본. 아무 줄도 고르지 않은 근거는 제목만 남긴다"""
    out = []
    for n, h in enumerate(hits, 1):
        lines = lines_of(h["chunk"], limit)
        keep = {j for i in picked.get(n, ()) for j in range(i - pad, i + pad + 1) if 1 <= j <= len(lines)}
        if keep:
            keep.add(1)
        keep |= {i for i, line in enumerate(lines, 1) if line.startswith("※") and any(w in line for w in NOTICE_WORDS)}
        parts, last = [], 0
        for i in sorted(keep):
            if last and i > last + 1:
                parts.append(GAP)
            parts.append(lines[i - 1])
            last = i
        text = "\n".join(parts) if parts else "(이 근거에서는 고른 줄 없음)"
        out.append({**h, "chunk": {**h["chunk"], "text": text}})
    return out


async def pick(messages, hits: list[dict], follow_up: bool, limit: int) -> tuple[list[dict], dict]:
    """(LLM에 보낼 근거, 기록). 실패하거나 아무 줄도 고르지 않으면 근거를 그대로 돌려준다"""
    counts = [len(lines_of(h["chunk"], limit)) for h in hits]
    model = os.getenv("RAG_SELECT_MODEL", gpu.LLM_MODEL)

    async def ask() -> str:
        return "".join([p async for p in gpu.chat_stream(build(messages, hits, follow_up, limit), MAX_TOKENS, 0.0, model)])
    try:
        picked = parse(await asyncio.wait_for(ask(), TIMEOUT), counts)
    except Exception as e:
        logger.warning("줄 고르기 실패, 근거 전체로 답함: %s: %s", type(e).__name__, e)
        return hits, {"fail": type(e).__name__}
    if picked is None:
        logger.warning("줄 고르기 결과를 읽지 못함, 근거 전체로 답함")
        return hits, {"fail": "format"}
    if not picked:
        return hits, {"empty": True, "lines": sum(counts)}
    narrowed = narrow(hits, picked, limit, int(os.getenv("RAG_SELECT_PAD", PAD)))
    return narrowed, {"lines": sum(counts), "picked": sum(len(s) for s in picked.values()), "sources": sorted(picked),
                      "chars": sum(len(h["chunk"]["text"]) for h in narrowed)}
