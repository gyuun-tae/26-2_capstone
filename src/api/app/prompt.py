"""Qwen에 보낼 지시문·근거 구성과, 답변 끝 정리 줄(@@META) 처리.

LLM은 본문 뒤 마지막 줄에 응답 유형·선택지·고정 링크 이름을 JSON으로 쓴다.
본문은 바로 흘려보내고 정리 줄은 화면에 내보내지 않는다 (MetaFilter). 정리 줄이 없거나 깨지면 일반 답변으로 본다.
"""
import json
import os
import re
from datetime import date, datetime, timedelta, timezone
from typing import NamedTuple

from app import lang, search
from app.actions import ACTIONS
from app.sources import META_LINE, locator_text

MARKER = "@@META"
CHUNK_CHARS = 3000  # 근거 하나당 글자 상한. 5개 + 대화 + 답변이 Qwen 최대 길이(16,384토큰) 안에 들게
HISTORY = 6  # 이전 대화는 최근 6개 메시지(3턴)까지
MAX_OPTIONS = 4

SYSTEM = """당신은 여수광양항만공사(YGPA)의 민원·항만 이용 안내 챗봇입니다. 사용자 메시지의 [근거]에 있는 내용만으로 답합니다.

규칙
1. 근거에 있는 사실만 씁니다. 금액·기간·자격·조건을 일반 지식으로 보충하거나 추측하지 않습니다.
2. 근거 번호는 내용을 쓴 문장과 목록 항목의 **맨 끝**에 [1] 또는 [1][2]처럼 붙입니다. 모든 문장·항목에 붙이고(이름만 나열하는 목록도 항목마다, 예: "1. 도서 대출 신청서[1]"), 문장 앞("[1]에 따르면")에는 쓰지 않습니다. [근거]에 없는 번호는 쓰지 않습니다.
3. 형식: 요약 한두 문장 → 빈 줄 → 절차가 있으면 "1." 번호 목록. 목록은 한 단계만 쓰고 하위 목록은 쓰지 않습니다. **굵게**까지만 쓰고 표·구분선(---)·HTML·링크 문법은 쓰지 않습니다.
4. URL·웹 주소·전화번호·이메일을 본문에 쓰지 않습니다. 링크와 서식 파일은 화면에 버튼으로 따로 제공됩니다. 정리 줄의 actions 이름도 본문에 쓰지 않습니다.
5. 근거로 답할 수 없으면 추측하지 말고 "확인한 공식 자료만으로는 답을 확정하기 어렵습니다. 담당 부서를 모르시면 아래 대표전화로 문의해 주세요."라고만 답합니다. 담당 부서·연락처를 물었는데 [근거]에 없을 때도 같습니다.
6. 되묻기: 답하기 전에 [근거] 제목들을 보고 질문의 대상이 하나로 정해지는지 확인합니다. 질문에 시설·서류·업무 이름이 없고 [근거]에 서로 다른 대상이 둘 이상 있으면(예: "사용료"에 체육시설 사용료와 항만시설 사용료, "출입증 신청"에 새 발급·기간 연장·분실) 한쪽을 골라 답하거나 "확인 불가"로 답하지 말고, 어느 경우인지 묻는 한 문장만 쓰고 선택지를 options에 2~4개 넣습니다. 질문에 대상이 분명하면 되묻지 않습니다.
7. 존댓말로 간결하게 답합니다. 질문이 영어 등 외국어로 쓰였으면 답(본문과 options)도 그 언어로 씁니다.
8. 관련 근거에 이용 제한·중단·휴관·예약 불가 같은 공지(예: "경보 해제 시까지 예약이 제한됨")가 있으면, 절차보다 먼저 답의 첫 문장에서 그 사실을 알립니다.
9. 근거 머리에 "기한 지난 조항 있음"이 붙어 있고 그 기한이 붙은 항목(예: "2024년 12월 31일까지 …")을 답에 쓰면, 그 기한을 함께 쓰고 지금도 적용되는지는 확인이 필요하다고 덧붙입니다. 기한이 다른 조항이 여럿 있다는 이유로 되묻지 않습니다.

답변 예시 (항만과 무관한 형식 예시. 내용은 반드시 [근거]에서만 가져옵니다)
도서관 회원증은 신분증을 가지고 안내데스크에서 발급받습니다[2].

1. 안내데스크에서 가입 신청서를 작성합니다[2]
2. 신분증을 확인받고 회원증을 받습니다[2][3]
@@META {"type": "answer", "options": [], "actions": [], "forms": []}

되묻기 예시
어느 시설의 사용료를 알고 싶으신가요?
@@META {"type": "clarify", "options": ["항만시설 사용료", "체육시설 사용료"], "actions": [], "forms": []}

답을 다 쓴 뒤 마지막 줄에 정리 줄을 한 번 씁니다 (사용자에게는 보이지 않습니다).
- type: 근거로 답했으면 "answer", 6번처럼 되물었으면 "clarify", 5번처럼 답할 수 없으면 "unknown"
- options: clarify일 때 선택지 문구 (각 20자 이내). 아니면 빈 목록
- forms·actions는 사용자가 신고·신청·발급·예약 같은 **절차를 물었을 때만** 채웁니다. 기관·시설 소개나 일반 설명 질문이면 둘 다 빈 목록
- forms: 사용자가 질문한 일을 하려면 직접 작성·제출해야 하는 서식의 근거 번호 (예: [2]가 그 서식이면 [2]). 서식을 묻지 않았거나 설명만 하는 답이면 빈 목록
- actions: 아래 이름 중 사용자가 바로 해야 할 일과 직접 관련된 것만. 없으면 빈 목록
"""
REMINDER = ("(대상이 여럿이면 되묻기 · 근거 번호는 문장·항목 맨 끝에 · 하위 목록·구분선 없이 · "
            "절차 목록 항목에는 근거에 있는 기한·담당을 함께 · "
            "작성할 서식을 안내했으면 그 번호를 forms에 · 마지막 줄에 @@META)")
# 인용 구절 대조 (RAG_QUOTE). 켜면 정리 줄에 근거 번호별 원문 구절을 적게 하고, 코드가 그 구절을 근거 글과 맞춰 본다 (app/quotes.py)
QUOTE_RULE = """
구절 적기 (정리 줄의 quotes)
- 본문에 쓴 근거 번호마다, 그 번호의 근거 글에서 한 군데를 골라 글자 그대로 복사한 구절을 하나 적습니다. 예: "quotes": {"2": "회원증은 신분증 지참 후 안내데스크에서 발급"}
- 구절은 답의 핵심(금액·기한·대상·서류 이름)이 들어 있는 부분으로 15~50자. 답에 쓴 문장을 옮기지 말고 근거의 표현 그대로 적습니다. 조사·어미를 바꾸거나 중간을 건너뛰지 않고, 떨어져 있는 말을 이어 붙이지 않습니다.
- 되묻거나 답할 수 없을 때는 "quotes": {}
"""
# 길이는 여기 적어야 지킨다 (규칙에만 적으면 평균 80자 → 응답이 1초 넘게 늦어진다). "30자 이내로 짧게"라고만 하면
# 복사하지 않고 표 값을 이어 붙여 짧은 구절을 지어낸다 → "그대로 복사한 한 토막"과 최소 길이를 함께 적는다
QUOTE_REMINDER = " · 쓴 근거 번호마다 quotes에 그 근거에서 그대로 복사한 한 토막(15~50자)"
ANSWER_EXAMPLE = '@@META {"type": "answer", "options": [], "actions": [], "forms": []}'
QUOTE_EXAMPLE = ('@@META {"type": "answer", "options": [], "actions": [], "forms": [], '
                 '"quotes": {"2": "회원증은 신분증 지참 후 안내데스크에서 발급", "3": "신분증 확인 후 회원증 교부"}}')
# 예시 구절은 일부러 예시 답의 문장과 다른 말투(문서 말투)로 적었다: 답 문장과 같으면 모델이 근거가 아니라 자기 답을 옮긴다
# 조건·범위 지키기 (RAG_SCOPE_RULE). 개발 묶음 환각 판정에서 가장 많은 유형이 "일부에만 해당하는 내용을 전부처럼 씀"이다
# (기준 27건 중 12건 — docs/handoff/39_dev_judge.md). 구절 대조는 구절이 근거에 있는지만 봐서 이 유형을 못 잡는다.
# 예시는 다른 예시들처럼 항만과 무관한 것으로 적었다 (개발 문항의 내용을 지시문에 넣지 않는다).
# 2026-11-30 개발 묶음 측정: 효과 없음 (환각 30 → 29, 고친 만큼 다른 문항에서 새로 틀림. 답 11% 길어짐) → 기본 off, 켜지 않는다.
# 측정을 되풀이할 수 있게 남겨 둔다
SCOPE_RULE = """
조건·범위 지키기
- 근거의 내용에 적용 대상·조건·예외·기한이 붙어 있으면("~인 경우에만", "~에 한하여", "~은 제외", "다만 ~", 괄호 안의 단서) 답에서도 같은 문장·항목 안에 함께 씁니다. 일부에만 해당하는 내용을 모두에게 해당하는 것처럼 쓰지 않습니다. 서류·절차 목록의 항목도 같습니다. 예: 근거가 "제출 서류: 1. 신청서 2. 재학증명서(학생인 경우에만 제출)"이면 목록에 "재학증명서"가 아니라 "재학증명서(학생인 경우에만)[2]"
- 근거가 지역·시설·종류별로 나눠 적은 내용(표의 구분 칸, 소제목)은 어느 것의 내용인지 이름을 붙여 씁니다. 예: 근거 표가 "본관: 평일 9~18시 / 분관: 평일 9~20시"이면 "이용 시간은 평일 9~18시입니다"가 아니라 "본관은 평일 9~18시, 분관은 평일 9~20시입니다[1]"
"""
SCOPE_REMINDER = " · 근거에 붙은 조건·예외·대상 구분(~인 경우, ~제외, 표의 구분 칸)은 답에도 함께"
SHORT_QUESTION = 15  # 이보다 짧은 질문(예: 되묻기에 고른 선택지)은 앞 질문과 합쳐서 본다
UNKNOWN_PHRASE = "답을 확정하기 어렵습니다"  # 지시문 5번 문구. 본문이 이 문구면 정리 줄과 상관없이 unknown
# 지시문 5번 문구 대신 "[근거]에 … 포함되어 있지 않습니다"처럼 쓰는 경우 (u02). 짧은 답에서만 본다.
# 화면에는 EvidenceWordFilter가 "[근거]"를 "확인한 공식 자료"로 바꿔 내보내므로 둘 다 잡는다
NO_EVIDENCE = re.compile(r"(근거\]?|공식 자료)에[^.]{0,60}(포함되어 있지 않|없습니다)")
NO_EVIDENCE_MAX = 200


def effective_question(messages, follow_up: bool = False) -> str:
    """이번 질문. 되묻기에 대한 짧은 답이거나 이어지는 질문(follow_up)이면 앞 질문과 합친다 (검색과 LLM에 같은 질문을 쓴다)"""
    last = messages[-1].content.strip()
    previous = [m.content for m in messages[:-1] if m.role == "user"]
    if (follow_up or len(last) < SHORT_QUESTION) and previous:
        # 앞 답이 되묻기(물음표로 끝남)였으면 선택지, 아니면 이어지는 질문 (h26: "담당 부서가 어디야?"를 선택지로 보면
        # LLM이 앞 질문만 다시 답한다)
        replied = next((m.content.strip() for m in reversed(messages[:-1]) if m.role == "assistant"), "")
        if replied.endswith("?"):
            return f"{previous[-1]}\n(앞 질문에 대한 사용자의 선택: {last})"
        return f"{previous[-1]}\n(이어지는 질문: {last})"
    return last


def quote_enabled() -> bool:
    return os.getenv("RAG_QUOTE", "off").lower() in ("on", "1", "true")


def scope_rule_enabled() -> bool:
    return os.getenv("RAG_SCOPE_RULE", "off").lower() in ("on", "1", "true")


def system_prompt(quote: bool = False) -> str:
    """quote=True일 때만 구절 적기 지시와 quotes가 든 예시를 붙인다 (끄면 글자까지 그대로).
    RAG_SCOPE_RULE을 켜면 조건·범위 지키기 지시를 덧붙인다"""
    system = SYSTEM.replace(ANSWER_EXAMPLE, QUOTE_EXAMPLE) if quote else SYSTEM
    text = system + "".join(f'  - "{key}": {desc}\n' for key, (_, desc, _) in ACTIONS.items())
    text = text + SCOPE_RULE if scope_rule_enabled() else text
    return text + QUOTE_RULE if quote else text


FOREIGN_NOTE = ("(The question is not in Korean. Write the answer and the options in the same language as the question. "
                "Keep the [n] citations and the @@META line as instructed.)")
# 대화 언어를 알면 이름으로 짚는다 — 한자만 쓴 일본어 질문을 중국어로 답하지 않게 (V3)
LANGUAGE_NAMES = {"en": "English", "ja": "Japanese", "zh": "Simplified Chinese"}
KST = timezone(timedelta(hours=9))
UNTIL = re.compile(r"(\d{4})년\s*(\d{1,2})월\s*(\d{1,2})일\s*까지")


def expired_until(text: str, today: date | None = None) -> list[str]:
    """근거 속 'YYYY년 M월 D일까지' 중 이미 지난 기한 (한시 감면 등. 규정 원문이 갱신되지 않았을 수 있다)"""
    today = today or datetime.now(KST).date()
    found = []
    for m in UNTIL.finditer(text):
        try:
            end = date(*map(int, m.groups()))
        except ValueError:
            continue
        label = f"{end.year}년 {end.month}월 {end.day}일까지"
        if end < today and label not in found:
            found.append(label)
    return found


# 법령·고시 조문 근거에 붙이는 표시 (RAG_LAW_NOTE). 법령의 일반 정의·기준을 이 항만에 실제로 있는 시설·장비·업체로
# 단정하는 답을 줄이려는 것 — "기한 지난 조항 있음"·이용 제한 공지처럼 지시문 문장을 늘리지 않고 해당 근거에만 붙이고
# 질문 옆에서 한 번 짚는다. 측정 전이라 기본 off (docs/handoff/37_law_note_def_scope.md)
LAW_FLAG = " · 법령·고시(일반 정의·기준 — 여수광양항의 실제 현황 아님)"
LAW_NOTE = ("\n(주의: 법령·고시 근거 {refs} — 법령의 정의·기준은 일반 규정이고, 여수광양항에 그 시설·장비·업체가 실제로 있다는 "
            "증거가 아닙니다. 질문이 여수광양항의 현황(무엇이 있는지·몇 개인지·누구인지)을 묻는데 현황 자료가 근거에 없으면, "
            "법령상 정의·기준이라고 밝혀서 답하고 여수광양항의 실제 현황은 확인되지 않는다고 덧붙이세요)")


def law_note_enabled() -> bool:
    return os.getenv("RAG_LAW_NOTE", "off").lower() in ("on", "1", "true")


def law_refs(hits: list[dict]) -> list[int]:
    """법령·고시 조문 근거의 번호. 법령 서식(내려받을 서식)은 세지 않는다 (search.kind와 같은 규칙)"""
    return [i for i, h in enumerate(hits, 1) if search.is_capped_law(h["chunk"])]


def evidence_text(chunk: dict, limit: int) -> str:
    """LLM에 보내는 근거 글: 설명 줄을 빼고 글자 상한을 둔다"""
    # 처리 과정에서 붙인 설명 줄(표 번호 YGPA-…-T001, 좌표 안내)은 빼고 보낸다: 답에 내부 번호가 새어 나오고 읽을 양만 는다
    text = "\n".join(line for line in chunk["text"].splitlines() if not META_LINE.match(line.strip()))
    return text if len(text) <= limit else text[:limit] + " …(이하 생략)"


def evidence_head(chunk: dict, text: str) -> str:
    """근거 머리줄(번호 뺀 것): 제목 · 위치 (날짜) · 붙임 표시. text는 evidence_text로 만든 근거 글 (기한 지난 조항을 찾는 데 쓴다)"""
    when = f" (수정일 {chunk['updated_at']})" if chunk.get("updated_at") else ""
    when = f" (시행 {chunk['effective_at']})" if chunk.get("effective_at") else when  # 법령·고시
    expired = expired_until(text)
    today = datetime.now(KST).date().isoformat()
    flag = f" · 기한 지난 조항 있음({', '.join(expired)} — 오늘 {today} 기준 이미 지남)" if expired else ""
    if law_note_enabled() and search.is_capped_law(chunk):
        flag = LAW_FLAG + flag
    return f"{chunk['title']} · {locator_text(chunk)}{when}{flag}"


def evidence_block(chunk: dict, limit: int) -> str:
    """LLM이 한 근거로 보는 글 전체: 머리줄 + 근거 글. 구절 대조는 이 글에 대고 본다 (모델이 머리줄의 제목·날짜를 구절로 옮기기도 한다)"""
    text = evidence_text(chunk, limit)
    return f"{evidence_head(chunk, text)}\n{text.strip()}"


def evidence(hits: list[dict], limit: int | None = None) -> str:
    """번호 붙인 근거 글. limit: 청크당 글자 수 (기본 RAG_CHUNK_CHARS)"""
    limit = limit or int(os.getenv("RAG_CHUNK_CHARS", CHUNK_CHARS))  # 실험용 조정값
    return "\n\n".join(f"[{i}] {evidence_block(h['chunk'], limit)}" for i, h in enumerate(hits, 1))


NOTICE_WORDS = ("제한", "중단", "휴관", "불가", "중지", "폐쇄")


def notices(hits: list[dict]) -> list[tuple[int, str]]:
    """근거 속 '※'로 시작하는 이용 제한 공지 줄 (근거 번호, 문장). 지시문 8번만으로는 자주 빠뜨려 따로 짚어 준다"""
    found = []
    for i, h in enumerate(hits, 1):
        for line in h["chunk"]["text"].splitlines():
            line = line.strip()
            if line.startswith("※") and any(w in line for w in NOTICE_WORDS):
                found.append((i, line))
    return found


RELATIVE_TIME = re.compile(r"작년|지난해|올해|금년|이번 ?달|지난 ?달|전월|내년|최근|요즘")


def build_messages(messages, hits: list[dict], follow_up: bool = False, language: str | None = None,
                   quote: bool = False) -> list[dict]:
    """지시문 + 최근 대화 + (근거 + 이번 질문). 근거는 이번 질문에만 붙인다"""
    history = [{"role": m.role, "content": m.content} for m in messages[:-1]][-HISTORY:]
    alert = "".join(f"\n(주의: 근거 [{i}]에 이용 제한 공지가 있습니다 — \"{line}\" 질문과 관련 있으면 첫 문장에서 알리세요)"
                    for i, line in notices(hits))
    if law_note_enabled() and (refs := law_refs(hits)):
        alert += LAW_NOTE.format(refs="".join(f"[{i}]" for i in refs))
    asked = effective_question(messages, follow_up)
    # 한글이 없는 질문(영어 등): 지시문 7번만으로는 한국어로 답하는 경우가 있어(t24) 질문 끝에 한 번 더 짚는다
    # language: rag_real이 정한 대화 언어 (화면에서 영어를 고르고 "TEU"만 친 경우도 영어). 없으면 질문으로 판단
    korean = lang.is_korean(asked) if language is None else language == "ko"
    named = LANGUAGE_NAMES.get(language or "")
    language = "" if korean else f"\n{FOREIGN_NOTE}" + (f" (Answer in {named}.)" if named else "")
    # "작년"·"올해" 같은 상대 날짜는 오늘 기준으로 풀게 한다 (h22: 2026년에 "작년"을 2024년 열로 읽음)
    # 날짜만 알려 주면 표의 마지막 열보다 한 해 앞을 '작년'으로 읽는 경우가 있어 연도를 직접 풀어 준다
    if RELATIVE_TIME.search(asked):
        today = datetime.now(KST).date()
        last_month = (today.replace(day=1) - timedelta(days=1))
        alert += (f"\n(오늘은 {today.isoformat()}입니다. 질문의 '작년·지난해'는 {today.year - 1}년, '올해·금년'은 {today.year}년, "
                  f"'지난달'은 {last_month.year}년 {last_month.month}월입니다. 근거 표에서 그 연도·월의 값을 쓰세요)")
    # REMINDER가 ")"로 끝나야 한다 (test_quotes.py에서 확인)
    extra = (SCOPE_REMINDER if scope_rule_enabled() else "") + (QUOTE_REMINDER if quote else "")
    reminder = REMINDER[:-1] + extra + ")" if extra else REMINDER
    question = f"[근거]\n{evidence(hits)}\n\n[질문]\n{asked}\n{alert}\n{reminder}{language}"
    return [{"role": "system", "content": system_prompt(quote)}, *history, {"role": "user", "content": question}]


# 정리 줄 시작 표식. LLM이 가끔 "@@META" 앞에 "forms: [1]"처럼 항목을 본문 줄로 따로 적어 그것도 표식으로 본다
# "작성할 서식: [5]"는 지시문 끝 요약("작성할 서식을 안내했으면 그 번호를 forms에")을 본문에 옮겨 적은 것 (h11: 이 [5]가 인용으로 세져 엉뚱한 서식 버튼)
MARKERS = (MARKER, "\nforms:", "\nactions:", "\noptions:", "\ntype:", "\n작성할 서식:")


class MetaFilter:
    """스트림에서 정리 줄 표식 이후를 걸러 낸다. 표시 조각이 표식의 앞부분일 수 있으면 다음 조각까지 잠시 붙잡는다"""

    def __init__(self):
        self.buffer, self.meta, self.found = "", "", False

    def feed(self, text: str) -> str:
        if self.found:
            self.meta += text
            return ""
        self.buffer += text
        hits = [(i, m) for m in MARKERS if (i := self.buffer.find(m)) >= 0]
        if hits:
            i, m = min(hits)
            out, self.meta, self.found, self.buffer = self.buffer[:i], self.buffer[i:], True, ""
            return out
        keep = max((n for m in MARKERS for n in range(min(len(m) - 1, len(self.buffer)), 0, -1)
                    if self.buffer.endswith(m[:n])), default=0)
        out, self.buffer = self.buffer[:len(self.buffer) - keep], self.buffer[len(self.buffer) - keep:]
        return out

    def flush(self) -> str:
        out, self.buffer = self.buffer, ""
        return out


class Meta(NamedTuple):
    kind: str = "answer"  # 응답 유형
    options: list[str] = []  # clarify 선택지
    keys: list[str] = []  # 고정 링크 이름
    forms: list[int] = []  # 내려받을 서식의 근거 번호 (서식 청크인지는 조립 쪽에서 확인)
    quotes: dict[int, list[str]] = {}  # 근거 번호별 원문 구절 (RAG_QUOTE)
    parsed: bool = False  # 정리 줄 JSON을 읽어 냈으면 True


def merge_pairs(pairs: list[tuple]) -> dict:
    """같은 항목이 두 번 나오면 ("forms": [1], "forms": []) 목록은 합치고, 목록이 아니면 처음 값을 쓴다 (뒤 값이 덮어써 버튼이 사라지던 문제)"""
    out = {}
    for key, value in pairs:
        if key not in out:
            out[key] = value
        elif isinstance(out[key], list) and isinstance(value, list):
            out[key] = out[key] + value
    return out


def parse_quotes(raw) -> dict[int, list[str]]:
    """정리 줄의 quotes. 값이 글이든 목록이든, 키가 글이든 수든("1"·"[1]"도) 받고 글이 아닌 값은 버린다"""
    if not isinstance(raw, dict):
        return {}
    out = {}
    for key, value in raw.items():
        if isinstance(key, str):  # "[1]"처럼 근거 번호 모양 그대로 적는 경우
            key = key.strip().strip("[]").strip()
        is_num = (isinstance(key, int) and not isinstance(key, bool)) or (isinstance(key, str) and key.isascii() and key.isdigit())
        items = [value] if isinstance(value, str) else value if isinstance(value, list) else []
        items = [q.strip() for q in items if isinstance(q, str) and q.strip()]
        if is_num and items:
            out[int(key)] = items
    return out


def parse_meta(meta: str) -> Meta:
    """형식이 깨지면 일반 답변 (버튼 없음)"""
    try:  # 표식 뒤 첫 JSON 객체 ("forms: [1]" 같은 줄이 앞에 있어도 @@META {...}를 찾는다)
        data, _ = json.JSONDecoder(object_pairs_hook=merge_pairs).raw_decode(meta[meta.index("{"):])
        if not isinstance(data, dict):
            return Meta()
    except ValueError:
        return Meta()
    kind = data.get("type") if data.get("type") in ("answer", "clarify", "unknown") else "answer"
    options = [o.strip() for o in data.get("options") or [] if isinstance(o, str) and 0 < len(o.strip()) <= 50]
    keys = [k for k in data.get("actions") or [] if isinstance(k, str) and k in ACTIONS]
    # 번호를 문자로 적는 경우가 있다 ("forms": ["1"])
    forms = [int(n) for n in data.get("forms") or []
             if (isinstance(n, int) and not isinstance(n, bool)) or (isinstance(n, str) and n.strip().isdigit())]
    forms = list(dict.fromkeys(forms))
    if kind == "clarify" and not options:  # 선택지 없는 되묻기 = 유형을 잘못 적은 일반 답변
        kind = "answer"
    return Meta(kind, options[:MAX_OPTIONS] if kind == "clarify" else [], keys, forms, parse_quotes(data.get("quotes")), True)


URL_OR_PHONE = re.compile(r"https?://|www\.|\b0\d{1,2}-\d{3,4}-\d{4}\b|[\w.+-]+@[\w-]+\.\w+")


def violations(text: str, n_sources: int) -> list[str]:
    """보내고 난 답변의 규칙 위반 (로그용): URL·전화번호·이메일, 없는 근거 번호"""
    found = []
    if URL_OR_PHONE.search(text):
        found.append("url_or_phone")
    if any(not 1 <= int(n) <= n_sources for n in re.findall(r"\[(\d+)\]", text)):
        found.append("bad_citation")
    if re.search(r"\[[a-z_]+\]", text):  # 고정 링크 이름(예: [port_mis])을 본문에 씀
        found.append("action_name")
    return found


RULE_LINE = re.compile(r"^\s*([-*_])(\s*\1){2,}\s*$")  # 구분선: ---, ***, ___ (사이 공백 허용)


class RuleLineFilter:
    """스트림에서 구분선 줄을 지운다. 줄 머리가 구분선일 수 있는 동안(-·*·_·공백만)만 붙잡고, 아니면 바로 내보낸다"""

    def __init__(self):
        self.held = ""  # 줄 머리에서 붙잡은 글자
        self.at_line_start = True

    def feed(self, text: str) -> str:
        out = []
        for ch in text:
            if not self.at_line_start:
                out.append(ch)
                self.at_line_start = ch == "\n"
            elif ch == "\n":
                if not RULE_LINE.match(self.held):
                    out.append(self.held + ch)
                self.held = ""
            elif ch in "-*_ \t":
                self.held += ch
            else:  # 구분선이 아님 → 붙잡은 글자와 함께 내보낸다
                out.append(self.held + ch)
                self.held, self.at_line_start = "", False
        return "".join(out)

    def flush(self) -> str:
        out, self.held = ("" if RULE_LINE.match(self.held) else self.held), ""
        return out


def uncited_lines(text: str) -> list[str]:
    """근거 번호가 없는 내용 줄 (개발용 점검: 규칙 2 준수율)"""
    return [line for line in text.splitlines() if line.strip() and not re.search(r"\[\d+\]", line)]


CONTACT = re.compile(r"https?://[^\s)\]]+|www\.[^\s)\]]+|[\w.+-]+@[\w-]+(?:\.[\w-]+)+|0\d{1,2}-\d{3,4}-\d{4}")
MASK = "(공식 안내 참고)"


class ContactFilter:
    """전화번호·이메일·URL이 근거에 글자 그대로 없으면 화면에 나가기 전에 가린다 (LLM이 지어낸 연락처 차단).
    단어 단위로 붙잡았다가 공백에서 검사하므로 단어 하나만큼 늦게 나간다"""

    def __init__(self, evidence: str):
        self.evidence, self.word, self.masked = evidence, "", []

    def _check(self, word: str) -> str:
        def replace(m):
            if m.group(0).rstrip(".,") in self.evidence:
                return m.group(0)
            self.masked.append(m.group(0))
            return MASK
        return CONTACT.sub(replace, word)

    def feed(self, text: str) -> str:
        out = []
        for ch in text:
            if ch.isspace():
                out.append(self._check(self.word) + ch)
                self.word = ""
            else:
                self.word += ch
        return "".join(out)

    def flush(self) -> str:
        out, self.word = self._check(self.word), ""
        return out


class CitationFilter:
    """근거 개수를 넘는 번호([20] 등)를 화면에 나가기 전에 지운다. 조문 번호(정의 제20호)를 근거 번호로 착각하는 경우가 있다.
    '['부터 숫자가 이어지는 동안만 붙잡는다"""

    def __init__(self, n_sources: int):
        self.n, self.held = n_sources, ""

    def feed(self, text: str) -> str:
        out = []
        for ch in text:
            if not self.held:
                if ch == "[":
                    self.held = ch
                else:
                    out.append(ch)
            elif ch.isdigit():
                self.held += ch
            elif ch == "]" and len(self.held) > 1:
                if 1 <= int(self.held[1:]) <= self.n:
                    out.append(self.held + ch)
                self.held = ""
            else:  # 근거 번호 모양이 아님 → 그대로 내보낸다
                out.append(self.held)
                self.held = ""
                out.append(self.feed(ch))
        return "".join(out)

    def flush(self) -> str:
        out, self.held = self.held, ""
        return out


class EvidenceWordFilter:
    """지시문 속 이름표 "[근거]"가 답변에 그대로 나오면("[근거]에 따르면", "[근거]에 … 없습니다") 사용자가 이해하는 말로 바꾼다.
    조각 경계에 걸친 경우를 위해 이름표의 앞부분과 같은 꼬리는 붙잡아 둔다"""
    WORD, PLAIN = "[근거]", "확인한 공식 자료"

    def __init__(self):
        self.held = ""

    def feed(self, text: str) -> str:
        text = (self.held + text).replace(self.WORD, self.PLAIN)
        keep = next((n for n in range(len(self.WORD) - 1, 0, -1) if text.endswith(self.WORD[:n])), 0)
        self.held = text[len(text) - keep:] if keep else ""
        return text[:len(text) - keep]

    def flush(self) -> str:
        out, self.held = self.held, ""
        return out
