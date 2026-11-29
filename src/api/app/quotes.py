"""인용 구절 대조 (RAG_QUOTE): 답이 쓴 근거 번호마다 LLM이 적은 원문 구절이 그 근거 글에 정말 있는지 확인하고,
확인되지 않은 근거 번호만 달린 줄은 답에서 뺀다. DB·네트워크 없이 글만 다루는 함수 모음이다.

흐름: verified(구절 확인) → filter_lines(줄 거르기) → renumber(번호 다시 매기기). check()가 이 셋을 묶는다.
"""
import re
from typing import NamedTuple

from app import prompt

MIN_QUOTE = 8  # 정규화한 구절의 최소 글자 수. 너무 짧은 구절("입니다")은 아무 근거에나 들어 있어 확인으로 치지 않는다
DROP_UNCITED = True  # 근거 번호가 없는 줄도 뺀다

# 구절 글자 대조(팀 GG 관문 G1과 같은 방식, aibc2026-gg engine/flow2/flow.py에서 옮김):
# 띄어쓰기 · 따옴표 · 표 칸 기호 · 쉼표 · 가운뎃점 모양 차이는 무시한다.
# 개정 꼬리표(<신설 2026.5.18> · [본조신설 …])는 양쪽에서 지운다(모델이 빼고 옮긴다). 「…」로 줄여 옮긴 구절은 조각마다 본다.
_SAME = str.maketrans({"～": "~", "∼": "~", "ㆍ": "·", "∙": "·", "•": "·", "․": "·", "‧": "·", "・": "·"})
_TAGS = re.compile(r"<[^<>]{0,60}>|\[[^\[\]]{0,120}\]")
_DROP = re.compile(r"[\s\"'“”‘’「」『』|,○◦●■□※]")
_ELLIPSIS = re.compile(r"\.{3,}|…|⋯|‥")
_ITEM = re.compile(r"^(?:\d+\.|[가-하]\.|[①-⑳]|제\d+항)")   # 「제N항」: 모델이 항 머리 「②」를 「제2항」으로 바꿔 옮긴다
# 짧은 괄호 글(「(이하 "시장"이라 한다)」 · 「(月齡)」)은 양쪽에서 지우고 본다. 모델이 빼고 옮겨 맞는 구절이 버려졌다
_PAREN = re.compile(r"\([^()]{0,40}\)")
# 호 · 목 · 항 머리(「 2. 」 「 다. 」 「 ③」) 앞에서도 조각을 나눈다: 모델이 머리 문장과 떨어진 호를 「…」 없이 이어 옮긴다
_ITEM_START = re.compile(r"(?:^|\s)(?=(?:\d{1,2}|[가-하])\.\s|[①-⑳])")

CITE = re.compile(r"\[(\d+)\]")
LIST_ITEM = re.compile(r"^(\s*)\d+\.(\s)")  # "1. 단계" 꼴 목록 머리


def _nq(s):
    return _DROP.sub("", _TAGS.sub("", (s or "").translate(_SAME)))


def quote_in(quote: str, text: str, paren: bool = False) -> bool:
    """quote가 text에 글자 그대로 있나(위 차이 무시). 「…」로 줄였거나 호를 건너뛰어 이어 옮겼으면 조각(2글자 이상)마다 있어야 한다.
    paren=True면 짧은 괄호 글을 양쪽에서 지우고 본다."""
    if paren:
        quote, text = _PAREN.sub("", quote or ""), _PAREN.sub("", text or "")
    t = _nq(text)
    parts = [_ITEM.sub("", _nq(q)) for p in _ELLIPSIS.split(quote or "") for q in _ITEM_START.split(p)]
    parts = [p for p in parts if len(p) >= 2]
    return bool(parts) and all(p in t for p in parts)


def verified(quotes: dict[int, list[str]], reads: list[dict], limit: int) -> set[int]:
    """구절이 하나라도 확인된 근거 번호(1부터). LLM이 본 글(evidence_text)에 대고 보고, 없는 번호와 너무 짧은 구절은 친다."""
    ok = set()
    for n, items in quotes.items():
        if not 1 <= n <= len(reads):
            continue
        text = prompt.evidence_text(reads[n - 1]["chunk"], limit)
        for q in items:
            if len(_nq(_ELLIPSIS.sub("", q))) >= MIN_QUOTE and (quote_in(q, text) or quote_in(q, text, paren=True)):
                ok.add(n)
                break
    return ok


def filter_lines(text: str, ok: set[int]) -> tuple[str, dict]:
    """줄마다 확인된 근거 번호가 있는 줄만 남기고, 남긴 줄에서 확인 안 된 [n]은 지운다. 목록 번호는 다시 매기고,
    빈 줄 모양(요약 → 빈 줄 → 목록)은 지키되 앞뒤 빈 줄과 겹친 빈 줄은 없앤다. 기록: kept, dropped_unverified, dropped_uncited"""
    stats = {"kept": 0, "dropped_unverified": 0, "dropped_uncited": 0}
    out, count = [], 0  # count: 지금 목록의 다음 번호 바탕
    for line in text.split("\n"):
        if not line.strip():
            if out and out[-1] != "":
                out.append("")
            continue
        cited = [int(n) for n in CITE.findall(line)]
        if not cited:
            if DROP_UNCITED:
                stats["dropped_uncited"] += 1
                continue
        elif not any(n in ok for n in cited):
            stats["dropped_unverified"] += 1
            continue
        line = CITE.sub(lambda m: m.group(0) if int(m.group(1)) in ok else "", line)
        item = LIST_ITEM.match(line)
        if item:
            count += 1
            line = LIST_ITEM.sub(lambda m: f"{m.group(1)}{count}.{m.group(2)}", line, count=1)
        else:
            count = 0
        out.append(line)
        stats["kept"] += 1
    while out and out[-1] == "":
        out.pop()
    return "\n".join(out), stats


def renumber(text: str) -> tuple[str, dict[int, int]]:
    """근거 번호를 처음 나온 순서대로 1부터 다시 매긴다. 반환: (본문, {옛 번호: 새 번호})"""
    mapping: dict[int, int] = {}
    for n in CITE.findall(text):
        mapping.setdefault(int(n), len(mapping) + 1)
    return CITE.sub(lambda m: f"[{mapping[int(m.group(1))]}]", text), mapping


class Checked(NamedTuple):
    text: str  # 다시 매긴 본문
    filtered: str  # 거르기만 한 본문 (옛 번호)
    mapping: dict[int, int]  # {옛 번호: 새 번호}
    stats: dict  # filter_lines 기록 + total(받은 구절 수) + verified(확인된 번호 수)
    format_fail: bool  # 정리 줄을 못 읽어 대조하지 못했다 (본문은 그대로)
    empty: bool  # 거르고 나니 남은 줄이 없다


def check(text: str, meta: "prompt.Meta", reads: list[dict], limit: int) -> Checked:
    """답 본문을 구절 대조로 거른다. 정리 줄을 못 읽었으면 그대로 통과(format_fail)"""
    total = sum(len(v) for v in meta.quotes.values())
    if not meta.parsed:
        return Checked(text, text, {}, {"total": total, "verified": 0}, True, False)
    ok = verified(meta.quotes, reads, limit)
    filtered, stats = filter_lines(text, ok)
    new, mapping = renumber(filtered)
    return Checked(new, filtered, mapping, {**stats, "total": total, "verified": len(ok)}, False, not filtered.strip())
