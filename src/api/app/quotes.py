"""인용 구절 대조 (RAG_QUOTE): 답이 쓴 근거 번호마다 LLM이 적은 원문 구절이 그 근거 글에 정말 있는지 확인하고,
확인되지 않은 근거 번호만 달린 줄은 답에서 뺀다. DB·네트워크 없이 글만 다루는 함수 모음이다.

흐름: locate(구절이 있는 근거 찾기) → move_citations(번호 옮기기) → filter_lines(줄 거르기) → renumber(번호 다시 매기기).
check()가 이 넷을 묶는다.
"""
from collections import Counter
from difflib import SequenceMatcher
import re
from typing import NamedTuple

from app import prompt

MIN_QUOTE = 8  # 정규화한 구절의 최소 글자 수. 너무 짧은 구절("입니다")은 아무 근거에나 들어 있어 확인으로 치지 않는다
DROP_UNCITED = True  # 근거 번호가 없는 줄도 뺀다
# 남긴 줄 안에서도 확인 안 된 번호만 달린 문장은 뺀다 ("…입니다[1]. …됩니다[2]."에서 [2]가 확인 안 되면 둘째 문장을 뺀다).
# 조정하면서 개발자가 끌 수 있다 (끄면 줄 단위로만 거르고, 남긴 줄의 확인 안 된 번호만 지운다)
DROP_SENTENCES = True
# 번호 없는 줄이라도 바로 아래 목록을 여는 줄("제출 서류는 다음과 같습니다.")은 그 목록의 항목이 하나라도 남으면 함께 남긴다.
# 숫자가 든 줄, 두 문장 이상인 줄, 긴 줄, "다음"·"아래"·끝의 ":"가 없는 줄("예약은 단체로만 가능합니다.")은 주장이라 뺀다. 끄면 목록이 머리말 없이 "1."부터 시작한다 (개발 묶음 36문항 중 다수가 그랬다)
KEEP_OPENERS = True
# 구절이 적은 번호의 근거에는 없고 다른 근거의 본문에 있으면, 본문의 그 번호를 구절이 있는 근거 번호로 바꾼다.
# Qwen이 이웃한 근거의 번호를 바꿔 적는 일이 잦다 (개발 묶음: 확인 안 된 구절 21개 중 12개, RAG_READ=doc에서)
MOVE_CITATIONS = True
# 거의 그대로인 구절도 확인으로 본다 (quote_near). Qwen은 구절을 글자 그대로 옮기지 못하는 일이 잦다: 어미·조사를 바꾸고
# 가운데를 "…" 없이 건너뛴다 (개발 묶음: 구절 72개 중 29개가 글자 그대로는 안 맞았고, 지시문으로는 줄지 않았다).
# 인정하는 차이는 셋뿐이다: 끝 어미, 조사 하나(와 준말 "하여"↔"해"), 한 구절 안에서 건너뛴 글. 낱말을 바꾸거나 덧붙인 구절은 인정하지 않는다
NEAR = True  # 끄면 글자 그대로만
NEAR_MIN = 12  # 정규화한 글자 수. 이보다 짧은 구절은 글자 그대로만 본다 (지시문의 구절 길이 15~50자에서 빈칸을 뺀 셈)
NEAR_SKIP = 60  # 건너뛴 근거 글의 최대 글자 수
NEAR_JOINS = 4  # 구절 하나에서 이어 붙인 자리(조사 차이·건너뜀)의 최대 수
# 가운데서 빠지거나 덧붙어도 되는 조사. "만"·"도"는 뜻을 바꾸므로("200만원" ↔ "200원", "회원은" ↔ "회원만") 넣지 않는다
PARTICLES = frozenset("은 는 이 가 을 를 의 에 로 으로".split())
PAIRS = frozenset({("은", "는"), ("이", "가"), ("을", "를"), ("와", "과"), ("로", "으로")})  # 서로 바꿔 써도 되는 조사 (받침 차이뿐인 짝)
ENDINGS = frozenset("다 한다 는다 된다 이다 함 됨 임 하며 하고 합니다 됩니다 입니다 습니다".split())  # 구절 끝에서 달라도 되는 어미
ENDING_START = frozenset("한하합됩된됨되함임입이는습다")  # 그 자리의 근거 글도 어미로 이어져야 한다 ("제출한다" ↔ "제출받은"은 탈락)
ENDING_REST = 10  # 어미가 다른 자리에서 근거 문장이 끝날 때까지 남은 글자 수의 상한 ("면제된다" ↔ "면제되는 대상에는 해당하지 않는다"는 탈락)
NEAR_BLOCK = 4  # 건너뛴 자리 앞뒤로 겹친 토막의 최소 글자 수 (끝의 한두 글자가 멀리서 우연히 맞은 것은 치지 않는다)
LINE = "\x00"  # 거의 그대로인지 볼 때 근거 글의 줄바꿈 자리에 넣는 표시
SPACE = "\x01"  # 같은 때 근거 글의 낱말 사이(빈칸·쉼표)에 넣는 표시. 건너뜀은 낱말 경계에서만 인정한다
DIGIT = re.compile(r"[0-9]")  # str.isdigit()은 "②"도 숫자로 본다
SEP = "\x02"  # 같은 때 근거 글의 쉼표·빗금·탭·표 칸 기호 자리에 넣는 표시: 나란히 놓인 말이나 표 칸의 경계
# 건너뛴 글에 있으면 안 되는 것: 문장·줄·표 칸·나열의 경계, 숫자 (다른 문장·행·항목의 말을 이어 붙인 구절.
# "A는 무료, B는 유료로 운영"에서 "A는 유료로 운영")
BOUNDARY = re.compile(r"[.;:—\-0-9·\x00\x02]")
# 건너뛴 글에 있으면 안 되는 것: 절을 잇는 말("…은 대통령령으로 정하고, …은 해양수산부령으로 정한다"에서 앞 주어 + 뒤 술어), 조건을 다는 말
CLAUSE = re.compile(r"하고|하며|이며|이고|으며|거나|하되|되며|되고|지만|는데|한하여|한해|한정|경우|때|[으하되이라다려시]면|[에게서로]만|다만|이외|외에는")
# 표 칸 기호·탭·쉼표·빗금 (수 안의 쉼표 "1,000"과 빗금 "1/2"는 아니다): 건너뛴 글에 있으면 다른 칸·다른 항목의 말을 이어 붙인 것이다
CELL = re.compile(r"[\t|│┃║｜]|(?<![0-9]),|,(?![0-9])")
SLASH = re.compile(r"(?<![0-9])/|/(?![0-9])")  # 빗금은 구절에도 남으므로 지우지 않고 뒤에 표시만 넣는다
# 건너뛴 글이나 어미 자리에 있으면 뜻이 뒤집혔을 수 있어 탈락 ("사용하여서는 안 된다" ↔ "사용한다", "하역하지 말 것" ↔ "하역한다")
NEGATION = re.compile(r"없|않|아니|아닌|못|불가|금지|제외|안된|안되|안됩|안돼|말것|말아|마시|마십|어렵|곤란|삼가")
SWAPS = frozenset({("하여", "해"), ("해", "하여"), ("되어", "돼"), ("돼", "되어"), ("하였", "했"), ("했", "하였")})  # 준말 (구절 쪽, 근거 쪽)
# 조문 번호("법 제9조제1항 전단에 따라"). 건너뛴 글에서 숫자로 치지 않는다 (정규화한 글에 쓴다. "제1항로"는 조문 번호가 아니다)
_REF = re.compile(r"(?:별지)?(?:제[0-9]+(?:조|항(?!로)|호)(?:의[0-9]+)?)+(?:서식)?")
_ITEM_HEAD = re.compile(r"(?<![0-9])[0-9]{1,2}\.")  # 호 머리 "2." (정규화한 글에 쓴다)
# 「(이하 "항만하역사업자"라 한다)」: 구절은 정의한 이름으로 옮긴다 (원문에 쓴다)
_DEFINE = re.compile(r"\(\s*이하\s*[\"“‘'「]?([^()\"“”‘’'「」]{1,30}?)[\"”’'」]?\s*이?라\s*한다\s*\)")
PIECE_GAP = 300  # "…"로 줄인 구절에서 조각 사이 근거 글의 최대 글자 수

# 구절 글자 대조(팀 GG 관문 G1과 같은 방식, aibc2026-gg engine/flow2/flow.py에서 옮김):
# 띄어쓰기 · 따옴표 · 표 칸 기호 · 쉼표 · 가운뎃점 모양 차이는 무시한다.
# 개정 꼬리표(<신설 2026.5.18> · [본조신설 …])는 양쪽에서 지운다(모델이 빼고 옮긴다). 「…」로 줄여 옮긴 구절은 조각마다 본다.
_SAME = str.maketrans({"～": "~", "∼": "~", "ㆍ": "·", "∙": "·", "•": "·", "․": "·", "‧": "·", "・": "·"})
_TAGS = re.compile(r"<[^<>]{0,60}>|\[[^\[\]]{0,120}\]")
_DROP = re.compile(r"[\s\"'“”‘’「」『』|,○◦●■□※─-╿]")  # ─-╿: 표 테두리 글자(┃ │ ─)
_ELLIPSIS = re.compile(r"\.{3,}|…|⋯|‥")
_ITEM = re.compile(r"^(?:\d+\.|[가-하]\.|[①-⑳]|제\d+항)")   # 「제N항」: 모델이 항 머리 「②」를 「제2항」으로 바꿔 옮긴다
# 짧은 괄호 글(「(이하 "시장"이라 한다)」 · 「(月齡)」)은 양쪽에서 지우고 본다. 모델이 빼고 옮겨 맞는 구절이 버려졌다
_PAREN = re.compile(r"\([^()]{0,40}\)")
# 호 · 목 · 항 머리(「 2. 」 「 다. 」 「 ③」) 앞에서도 조각을 나눈다: 모델이 머리 문장과 떨어진 호를 「…」 없이 이어 옮긴다
_ITEM_START = re.compile(r"(?:^|\s)(?=(?:\d{1,2}|[가-하])\.\s|[①-⑳])")

CITE = re.compile(r"\[(\d+)\]")
SPACED_CITE = re.compile(r"\s*\[(\d+)\]")  # 지울 때 앞 빈칸도 함께 ("문장 [2]." → "문장.")
LIST_ITEM = re.compile(r"^(\s*)(\d+)\.(\s)")  # "1. 단계" 꼴 목록 머리
DATE_LIKE = re.compile(r"\d+\.(?!\d)")  # 머리 뒤가 숫자+점이면 날짜다 ("2026. 3. 1.부터", "12. 31.까지"). 소수("3.5톤")는 아니다
# 문장 끝: 근거 번호 묶음에 마침표가 붙어 있고(뒤든 앞이든) 그 뒤가 빈칸이나 줄 끝일 때, 또는 번호 묶음이 줄 끝일 때.
# 마침표 없이 문장 가운데 달린 번호("신분증[1] 및 신청서[2]를")에서는 나누지 않는다: 나누면 문장이 중간에 잘린다
SENTENCE_END = re.compile(r"(?:\[\d+\])+[.!?。](?=\s|$)|(?<=[.!?。])(?:\[\d+\])+(?=\s|$)|(?:\[\d+\])+$")
REPEATED_CITE = re.compile(r"(\[\d+\])(?:[ \t]*\1)+")  # 번호를 옮긴 뒤 겹친 "[1][1]" (줄을 넘지 않는다)
OPENER_MAX = 60  # 목록을 여는 줄의 최대 글자 수
# 목록을 여는 줄에 있는 말 ("…는 다음과 같습니다.", "다음 서류를 제출합니다.", "제출 서류:"). 없으면 번호 없는 주장으로 보고 뺀다
OPENER = re.compile(r"(?:다음|아래)(?:과|와)?\s*같|다음\s*\S{0,8}?\s*(?:서류|절차|순서|사항|단계|내용|요건|조건|방법)|:$")
OPENER_CLAUSE = re.compile(r"이며|이고|하며|하고|으며|지만|는데")  # 여는 줄에 주장을 이어 붙인 것 ("주차는 무료이며 서류는 다음과 같습니다.")
# filter_lines 기록 칸
STATS = ("kept", "dropped_unverified", "dropped_uncited", "dropped_sentences", "stripped_citations", "kept_openers")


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


def quote_near(quote: str, text: str) -> bool:
    """글자 그대로는 아니지만 거의 그대로 옮긴 구절인가 (NEAR). 구절의 글자가 모두 순서대로 근거에 있어야 하고, 차이는 셋만 인정한다:
    - 구절 끝의 어미가 다르다 ("체결하여야 한다" ↔ "체결하여야 함"). 근거 쪽도 그 자리가 어미이고 부정 표현이 없어야 한다
    - 가운데의 조사 하나가 빠졌거나 같은 짝으로 바뀌었다 ("위험물의 하역" ↔ "위험물 하역", "은" ↔ "는"), 준말로 썼다 ("실시하여야" ↔ "실시해야")
    - 한 구절 안에서 가운데 낱말들을 건너뛰었다 ("신고서를 [지방해양수산청장에게] 제출하여야"). 건너뛴 글은 낱말 경계에서 시작해 끝나고
      NEAR_SKIP자 이하이며, 문장·줄·표 칸·나열(쉼표·빗금·가운뎃점)의 경계, 숫자(조문 번호는 괜찮다), 부정 표현,
      절을 잇거나 조건을 다는 말(CLAUSE)이 없어야 한다. 그래서 "신고서를 [A, B 또는 C에게] 제출"처럼 나열을 건너뛴 구절도 탈락한다
      ("A는 무료, B는 유료로 운영"에서 "A는 유료로 운영"과 구별할 수 없다)
    낱말을 바꾼 구절("이상" ↔ "이하"), 앞에 말을 덧붙인 구절, 숫자 가운데서 잘리는 구절("10일" ↔ "100일")은 탈락한다"""
    if not NEAR:
        return False
    a, text = _nq(_ELLIPSIS.sub("", quote or "")).rstrip("."), text or ""
    if len(a) < NEAR_MIN:
        return False
    # 근거 글은 두 가지로 본다: 「(이하 "X"라 한다)」를 X로 바꾼 글, 짧은 괄호 글을 지운 글 (모델은 괄호 글을 빼고 옮긴다).
    # 숫자·부정 표현이 든 괄호 글은 지우지 않고 경계로 둔다 ("개시일(30일 전까지를 말한다) 이전에"에서 괄호를 건너뛴 구절은 탈락)
    for variant in dict.fromkeys((_DEFINE.sub(r"\1", text), _PAREN.sub(lambda m: " . " if _loaded(m.group(0)) else "", text))):
        b, bounds = _mark(variant)
        if _aligned(a, b, bounds) is not None:
            return True
        for ending in ENDINGS:  # 끝 어미를 떼고 맞춰 본다. 근거도 그 자리에서 어미로 이어져 곧 문장이 끝나고, 거기까지 부정 표현이 없어야 한다
            if a.endswith(ending) and len(a) - len(ending) >= MIN_QUOTE:
                end = _aligned(a[:-len(ending)], b, bounds)
                if end is None or b[end:end + 1] not in ENDING_START:
                    continue
                tail = b[end:end + 3 * ENDING_REST].replace(SEP, "")
                rest = re.split(r"[.\x00]", tail)[0]  # 근거 문장의 남은 글 (그 줄에서)
                # 부정 표현은 줄이 바뀐 뒤에 올 수도 있다 ("적용하지\n않는다."): 줄바꿈을 넘어 문장이 끝날 때까지 본다
                if len(rest) <= ENDING_REST and not NEGATION.search(tail.replace(LINE, "").split(".")[0]):
                    return True
    return False


def _loaded(s: str) -> bool:
    """숫자나 부정 표현이 든 글인가 (지우거나 건너뛰면 뜻이 달라질 수 있다)"""
    return bool(DIGIT.search(s) or NEGATION.search(_nq(s)))


def _mark(text: str) -> tuple[str, set[int]]:
    """근거 글을 정규화하되 줄바꿈은 LINE으로, 표 칸 기호·쉼표·빗금 자리는 SEP로 남기고,
    낱말이 시작하는 자리(빈칸·쉼표·줄바꿈 뒤)를 함께 돌려준다"""
    text = SLASH.sub("/" + SEP + SPACE, CELL.sub(SEP + SPACE, text.replace("\n", LINE + SPACE)))
    marked = _nq(re.sub(r"[ \t\r\f\v,]+", SPACE, text))
    out, bounds = [], {0}
    for ch in marked:
        if ch == SPACE:
            bounds.add(len(out))
            continue
        if ch in (LINE, SEP):
            bounds.add(len(out))
        out.append(ch)
    return "".join(out), bounds


def _cuts_number(t: str, start: int, end: int) -> bool:
    """t[start:end]가 숫자 가운데서 시작하거나 끝나나 ("100일"의 "10", "1,000원"의 "000원"): 그러면 다른 수다"""
    return bool((start and DIGIT.match(t[start - 1]) and DIGIT.match(t[start]))
                or (end < len(t) and DIGIT.match(t[end - 1]) and DIGIT.match(t[end])))


def _aligned(a: str, b: str, bounds: set[int]) -> int | None:
    """a(정규화한 구절)의 글자가 모두 순서대로 b(_mark한 근거)에 있고, 이어 붙인 자리가 조사 차이나 한 구절 안 건너뜀뿐이면
    b에서 a가 끝난 자리. 아니면 None"""
    blocks = [m for m in SequenceMatcher(None, a, b, autojunk=False).get_matching_blocks() if m.size]
    if not blocks or blocks[0].a != 0 or blocks[-1].a + blocks[-1].size != len(a):
        return None
    if any(_cuts_number(b, m.b, m.b + m.size) for m in blocks):
        return None
    joins = 0  # 조사 차이·준말·건너뜀으로 이어 붙인 자리 수 (줄바꿈·쉼표 자리는 세지 않는다)
    for p, m in zip(blocks, blocks[1:]):
        start, end = p.b + p.size, m.b  # 근거 쪽에서 안 겹친 자리
        gap_a, gap_b = a[p.a + p.size:m.a], b[start:end]  # 구절 쪽, 근거 쪽에서 안 겹친 글
        if DIGIT.match(a[m.a - 1]) and DIGIT.match(a[m.a]):  # 구절의 수를 두 군데 숫자로 이어 만들었다
            return None
        if gap_b and not gap_a and not gap_b.strip(LINE + SEP):  # 줄이 바뀐 자리, 쉼표·표 칸 기호 자리: 그대로 이어 옮긴 것이다
            continue
        joins += 1
        if joins > NEAR_JOINS:
            return None
        if (gap_a, gap_b) in SWAPS:  # 준말
            continue
        if gap_a or gap_b in PARTICLES:  # 조사 자리: 같은 짝끼리 바꿨거나 하나가 빠졌다. 낱말 끝이어야 하고 숫자 바로 뒤는 안 된다
            swapped = (gap_a, gap_b) in PAIRS or (gap_b, gap_a) in PAIRS
            dropped = (not gap_a and gap_b in PARTICLES) or (not gap_b and gap_a in PARTICLES)
            if not (swapped or dropped) or end not in bounds or DIGIT.match(a[p.a + p.size - 1]):
                return None
            continue
        skipped = _REF.sub("", gap_b)  # 건너뛴 글: 낱말 경계에서 시작하고 끝나야 한다 ("취소하여야" ↔ "하여야"는 탈락)
        if (start not in bounds or end not in bounds or min(p.size, m.size) < NEAR_BLOCK or len(skipped) > NEAR_SKIP
                or BOUNDARY.search(skipped) or CLAUSE.search(gap_b) or NEGATION.search(b[max(0, start - 2):end + 2])):
            return None
    return blocks[-1].b + blocks[-1].size


def quote_exact(quote: str, text: str) -> bool:
    """quote가 text에 글자 그대로 있나 (quote_in과 같은 정규화). quote_in보다 엄격한 점:
    - 숫자 가운데서 시작하거나 끝나는 자리는 치지 않는다 ("신청일부터 10" ↔ "신청일부터 100일")
    - 「…」로 줄였거나 호를 건너뛰어 이어 옮긴 구절은 조각이 순서대로 있어야 하고, 조각 사이 근거 글이 PIECE_GAP자 이하이며
      부정 표현과 숫자(조문 번호·호 머리는 괜찮다)가 없어야 한다 ("소형차 요금은 … 10,000원", "발급받을 수 … 있습니다"는 탈락)
    - 짧은 괄호 글을 지우고도 보되, 숫자·부정 표현이 든 괄호 글은 지우지 않는다"""
    def unloaded(s):
        return _PAREN.sub(lambda m: m.group(0) if _loaded(m.group(0)) else "", s or "")
    return any(_in_order(_pieces(q), _nq(t)) for q, t in ((quote, text), (unloaded(quote), unloaded(text))))


def _pieces(quote: str) -> list[str]:
    parts = [_ITEM.sub("", _nq(q)) for p in _ELLIPSIS.split(quote or "") for q in _ITEM_START.split(p)]
    return [p for p in parts if len(p) >= 2]


def _in_order(parts: list[str], t: str) -> bool:
    pos = prev = 0
    for k, p in enumerate(parts):
        i = t.find(p, pos)
        while i >= 0 and _cuts_number(t, i, i + len(p)):
            i = t.find(p, i + 1)
        if i < 0:
            return False
        gap = t[prev:i]
        if k and (len(gap) > PIECE_GAP or NEGATION.search(gap) or DIGIT.search(_ITEM_HEAD.sub("", _REF.sub("", gap)))):
            return False
        pos = prev = i + len(p)
    return bool(parts)


def _same(quote: str) -> str:
    """같은 구절인지 견줄 값 (끝 마침표 차이는 무시)"""
    return _nq(quote).rstrip(".")


def locate(quotes: dict[int, list[str]], reads: list[dict], limit: int, move: bool | None = None, forms=()) -> dict[int, int]:
    """{적은 근거 번호: 구절이 실제로 있는 근거 번호}(1부터). 없는 번호와 너무 짧은 구절은 친다.
    - 구절이 그 번호의 근거 본문에 있으면(글자 그대로, 아니면 거의 그대로) 그 번호. 머리줄(제목·날짜)과 본문에 걸친 구절도 인정한다.
      머리줄에만 있는 구절은 그 번호가 작성할 서식(forms)일 때만 인정한다: 제목은 주장을 뒷받침하지 않지만, 서식을 가리킬 때는 제목이 근거다
    - 없고 move가 켜져 있으면(기본 MOVE_CITATIONS) 구절이 본문에 글자 그대로 있는 다른 근거 중 앞 순서.
      글자 그대로인 근거가 없으면, 거의 그대로 있는 다른 근거가 딱 하나일 때만 그 근거 (둘 이상이면 어느 근거인지 알 수 없다).
      여러 번호에 똑같이 적은 구절과 서식 번호는 옮기지 않는다 (서식 번호를 옮기면 내려받기 버튼이 다른 근거를 가리킨다)"""
    move = MOVE_CITATIONS if move is None else move
    bodies = [prompt.evidence_text(h["chunk"], limit) for h in reads]
    heads = [prompt.evidence_head(h["chunk"], body) for h, body in zip(reads, bodies)]
    counts = Counter(s for items in quotes.values() for s in {_same(q) for q in items})  # 구절 → 그 구절을 적은 번호 수
    exact = quote_exact

    def own(q, i):  # 그 번호의 근거에서 확인되나
        if exact(q, bodies[i]) or quote_near(q, bodies[i]):
            return True
        if i + 1 in forms:  # 서식을 가리킨 번호는 머리줄(제목)만 옮긴 구절도 인정
            return exact(q, f"{heads[i]}\n{bodies[i]}")
        # 머리줄에서 본문으로 이어지는 한 토막("…"로 줄이지 않은 것)만 인정한다. 머리줄에만 있는 구절은 인정하지 않는다
        return not _ELLIPSIS.search(q) and exact(q, f"{heads[i]}\n{bodies[i]}") and not exact(q, heads[i])

    where = {}
    for n, items in quotes.items():
        if not 1 <= n <= len(reads):
            continue
        items = [q for q in items if len(_nq(_ELLIPSIS.sub("", q))) >= MIN_QUOTE]
        if any(own(q, n - 1) for q in items):
            where[n] = n
        elif move and n not in forms:
            only = [q for q in items if counts[_same(q)] == 1]  # 이 번호에만 적은 구절
            m = next((i for i in range(len(reads)) if i != n - 1 and any(exact(q, bodies[i]) for q in only)), None)
            if m is None:  # 글자 그대로인 근거가 없으면, 거의 그대로 있는 근거가 딱 하나일 때만 그 근거로
                near = [i for i in range(len(reads)) if i != n - 1 and any(quote_near(q, bodies[i]) for q in only)]
                m = near[0] if len(near) == 1 else None
            if m is not None:
                where[n] = m + 1
    return where


def verified(quotes: dict[int, list[str]], reads: list[dict], limit: int, forms=()) -> set[int]:
    """구절이 하나라도 그 번호의 근거에서 확인된 근거 번호(1부터). 다른 근거로 옮기는 것은 치지 않는다"""
    return set(locate(quotes, reads, limit, move=False, forms=forms))


def move_citations(text: str, where: dict[int, int]) -> tuple[str, int]:
    """본문의 [n]을 구절이 있는 근거 번호 [where[n]]로 바꾼다. 구절이 확인되지 않은 번호(where에 없음)는 [0]으로 바꿔
    뒤에서 걸러지게 한다: 다른 번호가 옮겨 와 그 번호가 확인된 것으로 바뀌어도, 원래 그 번호를 달았던 줄은 확인된 것이 아니다.
    겹친 번호("[1][1]")는 하나로 줄인다. 반환: (본문, 다른 근거로 옮긴 번호 수)"""
    count = 0

    def swap(m):
        nonlocal count
        n = int(m.group(1))
        count += n in where and where[n] != n
        return f"[{where.get(n, 0)}]"
    return REPEATED_CITE.sub(r"\1", CITE.sub(swap, text)), count


def opens_kept_list(lines: list[str], items: dict[int, int], kept: dict[int, str], i: int) -> bool:
    """i번 줄이 목록을 여는 줄인가: 목록 항목이 아니고, "다음"·"아래"가 들었거나 ":"로 끝나는 숫자 없는 짧은 한 문장이며,
    바로 아래(빈 줄 건너)에서 목록이 1번부터 시작하고 그 목록의 항목이 하나라도 남았다"""
    line = lines[i].strip()
    if (i in items or len(line) > OPENER_MAX or any(ch.isdigit() for ch in line) or re.search(r"[.!?。]", line.rstrip("*_\"') ")[:-1])
            or not OPENER.search(line) or OPENER_CLAUSE.search(line)):
        return False
    j = i + 1
    while j < len(lines) and not lines[j].strip():
        j += 1
    if items.get(j) != 1:
        return False
    for k in range(j, len(lines)):
        if lines[k].strip() and (k not in items or (k > j and items[k] == 1)):  # 목록이 끝났거나 새 목록이 시작됐다
            return False
        if k in kept:
            return True
    return False


def list_items(lines: list[str]) -> dict[int, int]:
    """목록 항목인 줄 번호 → 원래 목록 번호 (거르기 전 줄 기준, 뺄 줄도 센다).
    번호가 1이거나 바로 앞 항목 번호 + 1이고, 머리 뒤가 숫자+점(날짜)이 아닐 때만 목록 항목이다"""
    items, prev = {}, None
    for i, line in enumerate(lines):
        m = LIST_ITEM.match(line)
        if not m or DATE_LIKE.match(line[m.end():].lstrip()):
            continue
        n = int(m.group(2))
        if n == 1 or (prev is not None and n == prev + 1):
            items[i] = prev = n
    return items


def drop_sentences(body: str, ok: set[int]) -> tuple[str, int]:
    """줄을 문장 끝(근거 번호 묶음 뒤)에서 나눠, 단 번호가 하나도 확인 안 된 문장을 뺀다. 번호 없는 문장은 둔다. 반환: (줄, 뺀 문장 수)"""
    parts, pos = [], 0
    for m in SENTENCE_END.finditer(body):
        parts.append(body[pos:m.end()])
        pos = m.end()
    parts.append(body[pos:])  # 마지막 번호 뒤에 남은 글
    kept, removed, first_removed = [], 0, False
    for j, p in enumerate(parts):
        cited = [int(n) for n in CITE.findall(p)]
        if cited and not any(n in ok for n in cited):
            removed += 1
            first_removed = first_removed or j == 0
        else:
            kept.append(p)
    out = "".join(kept)
    return (out.lstrip() if first_removed else out), removed  # 첫 문장이 빠졌으면 남은 앞 빈칸도 지운다


def filter_lines(text: str, ok: set[int]) -> tuple[str, dict]:
    """줄마다 확인된 근거 번호가 있는 줄만 남기고, 남긴 줄에서 확인 안 된 번호만 달린 문장(DROP_SENTENCES)과 확인 안 된 [n]은 지운다.
    목록 번호는 다시 매기고(날짜로 시작하는 줄은 목록이 아니다), 빈 줄 모양(요약 → 빈 줄 → 목록)은 지키되 앞뒤 빈 줄과 겹친 빈 줄은 없앤다.
    번호 없는 줄은 빼되(DROP_UNCITED), 남은 목록을 여는 줄은 남긴다(KEEP_OPENERS).
    기록: kept, dropped_unverified, dropped_uncited, dropped_sentences(뺀 문장), stripped_citations(남긴 문장에서 지운 번호),
    kept_openers(남긴 목록 여는 줄, kept에도 센다)"""
    stats = dict.fromkeys(STATS, 0)
    lines = text.split("\n")
    items = list_items(lines)

    def strip(m):
        if int(m.group(1)) in ok:
            return m.group(0)
        stats["stripped_citations"] += 1
        return ""

    # 1) 줄마다 남길 본문을 정한다 (목록 머리는 뺀 글). 번호 없는 줄은 목록을 여는 줄인지 2)에서 본다
    kept: dict[int, str] = {}
    uncited = []
    for i, line in enumerate(lines):
        if not line.strip():
            continue
        cited = [int(n) for n in CITE.findall(line)]
        if not cited and DROP_UNCITED:
            uncited.append(i)
            continue
        if cited and not any(n in ok for n in cited):
            stats["dropped_unverified"] += 1
            continue
        item = LIST_ITEM.match(line) if i in items else None
        body = line[item.end():] if item else line
        if DROP_SENTENCES and cited:
            body, removed = drop_sentences(body, ok)
            stats["dropped_sentences"] += removed
            if not body.strip():  # 남은 문장이 없다
                stats["dropped_unverified"] += 1
                continue
        kept[i] = SPACED_CITE.sub(strip, body)
    # 2) 번호 없는 줄: 남은 목록을 여는 줄만 남긴다
    for i in uncited:
        if KEEP_OPENERS and opens_kept_list(lines, items, kept, i):
            kept[i] = lines[i]
            stats["kept_openers"] += 1
        else:
            stats["dropped_uncited"] += 1
    # 3) 남긴 줄을 잇는다. 목록 번호는 남긴 항목만 세어 다시 매긴다
    out, count = [], 0  # count: 지금 목록에서 남긴 항목 수 (원래 번호 1에서 새 목록)
    for i, line in enumerate(lines):
        if items.get(i) == 1:
            count = 0
        if not line.strip():
            if out and out[-1] != "":
                out.append("")
            continue
        if i not in kept:
            continue
        head = ""
        if i in items:
            item = LIST_ITEM.match(line)
            count += 1
            head = f"{item.group(1)}{count}.{item.group(3)}"
        out.append(head + kept[i])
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
    filtered: str  # 거르기만 한 본문 (근거 순서 번호. 구절이 다른 근거에 있던 번호는 그 근거 번호로 옮긴 뒤)
    mapping: dict[int, int]  # {근거 순서 번호: 새 번호}
    stats: dict  # filter_lines 기록 + total(받은 구절 수) + verified(구절이 확인된 근거 수) + moved(다른 근거로 옮긴 번호 수)
    format_fail: bool  # 정리 줄을 못 읽어 대조하지 못했다 (본문은 그대로)
    empty: bool  # 거르고 나니 남은 줄이 없다


def check(text: str, meta: "prompt.Meta", reads: list[dict], limit: int) -> Checked:
    """답 본문을 구절 대조로 거른다. 정리 줄을 못 읽었으면 그대로 통과(format_fail)"""
    total = sum(len(v) for v in meta.quotes.values())
    if not meta.parsed:  # 기록 칸은 늘 같게 (거르지 않았으니 0)
        return Checked(text, text, {}, {**dict.fromkeys(STATS, 0), "total": total, "verified": 0, "moved": 0}, True, False)
    where = locate(meta.quotes, reads, limit, forms=set(meta.forms))
    text, moved = move_citations(text, where)  # 확인 안 된 번호는 [0]이 되어 아래에서 빠진다
    ok = set(where.values())
    filtered, stats = filter_lines(text, ok)
    new, mapping = renumber(filtered)
    return Checked(new, filtered, mapping, {**stats, "total": total, "verified": len(ok), "moved": moved}, False, not filtered.strip())
