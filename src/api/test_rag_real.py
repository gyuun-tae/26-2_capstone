"""실제 RAG 조립 확인 (GPU·DB 없이 가짜 응답으로): uv run python test_rag_real.py"""
import json
import os
import tempfile
from unittest.mock import patch

tmp = tempfile.mkdtemp()
os.environ["DATABASE_URL"] = f"sqlite:///{tmp}/test.db"
os.environ["CHROMA_PATH"] = f"{tmp}/chroma"
os.environ["RAG_MODE"] = "real"
os.environ["RAG_RERANK"] = "off"  # 재정렬은 test_rerank.py에서

from fastapi.testclient import TestClient  # noqa: E402
import httpx  # noqa: E402
from sqlalchemy import select  # noqa: E402

from app import gpu, prompt, rag_real, search  # noqa: E402
from app.db import SessionLocal  # noqa: E402
from app.main import app  # noqa: E402
from app.models import ChatLog  # noqa: E402
from app.schemas import Message  # noqa: E402
from test_sources import form, html_text, pdf_article  # noqa: E402

c = TestClient(app)
HITS = [{"chunk": html_text | {"chunk_id": "h1", "text": html_text["text"] + "\n- Port-MIS로 신고"}, "score": 0.7},
        {"chunk": form | {"chunk_id": "f1"}, "score": 0.6}]
calls = {"embed": [], "chat": []}


def run(question, llm_pieces, hits=HITS, history=(), embed=None):
    """가짜 임베딩·검색·생성으로 /chat을 호출해 [(이벤트, 데이터)]를 돌려준다"""
    async def fake_embed(text):
        calls["embed"].append(text)
        return [0.1] * 1024

    async def fake_chat(messages, max_tokens, temperature, model=gpu.LLM_MODEL):
        if model != gpu.LLM_MODEL:  # 판정은 이 시험의 답변 조각을 받지 않는다 (판정 시험은 아래 14번)
            yield "있음"
            return
        calls["chat"].append(messages)
        for p in llm_pieces:
            if isinstance(p, Exception):
                raise p
            yield p

    msgs = [*history, {"role": "user", "content": question}]
    with patch.object(gpu, "embed", embed or fake_embed), patch.object(gpu, "chat_stream", fake_chat), \
            patch.object(search, "search", lambda v, k, q="", max_law=None: hits(q) if callable(hits) else hits):
        body = c.post("/chat", json={"messages": msgs}).text
    return [(b.split("\n")[0].removeprefix("event: "), json.loads(b.split("\n")[1].removeprefix("data: ")))
            for b in body.strip().split("\n\n")]


def text_of(events):
    return "".join(d["text"] for e, d in events if e == "token")


# 1. 답변: 정리 줄이 여러 조각에 걸쳐 와도 화면에 나가지 않고, 고른 서식 버튼 + 고른 고정 링크가 붙는다
ev = run("선박제원 신고는 어떻게 하나요?", ["회원가입 후 신청합니다[1].\n\n1. 신고서 작성[2]\n", "@@", "ME",
                                     'TA {"type": "answer", "options": [], "actions": ["port_mis", "없는이름"], "forms": [2]}'])
assert [e for e, _ in ev][-2:] == ["sources", "done"], ev
assert "@" not in text_of(ev) and text_of(ev).startswith("회원가입"), text_of(ev)
sources, done = ev[-2][1], ev[-1][1]
assert [s["chunk_id"] for s in sources] == ["h1", "f1"]
assert done["answer_type"] == "answer" and done["options"] == []
assert [(a["type"], a.get("source_ref")) for a in done["actions"]] == [("download", 2), ("link", None)], done["actions"]
msgs = calls["chat"][-1]
assert msgs[0]["role"] == "system" and "port_mis" in msgs[0]["content"]
assert "[1] 문서 · 신청자격 · 신청절차" in msgs[-1]["content"] and "[2] 선박제원신고서 · 서식 전체" in msgs[-1]["content"]
with SessionLocal() as db:
    log = db.scalars(select(ChatLog).order_by(ChatLog.id.desc())).first()
    assert "@@META" not in log.answer and log.answer_type == "answer"
    # 단계별 시간은 측정용으로 로그에만 남는다 (화면 이벤트에는 없음). 거친 단계만, 재정렬·판정은 꺼져 있어 없음
    assert set(log.timings) == {"embed_s", "search_s", "llm_s", "first_token_s", "total_s"}, log.timings
    assert all(isinstance(v, float) and v >= 0 for v in log.timings.values()) and log.timings["total_s"] >= log.timings["first_token_s"]
    assert "timings" not in ev[-1][1]

# 1-1. GPU 서버에 닿지 않으면(터널 꺼짐·관문 502) 오류 화면 대신 안내 + 대표전화, 로그에 gpu_unavailable
for failure in (httpx.ConnectError("[Errno -2] Name or service not known"), gpu.GpuError("임베딩 실패 502")):
    async def down(text, failure=failure):
        raise failure
    ev = run("선박 입항 신고는 어떻게 하나요?", ["안 불림"], embed=down)
    assert [e for e, _ in ev] == ["token", "sources", "done"], ev
    assert text_of(ev) == rag_real.GPU_DOWN_TEXT and ev[1][1] == []
    assert ev[-1][1]["answer_type"] == "answer" and [a["label"] for a in ev[-1][1]["actions"]] == ["여수광양항만공사 대표전화"]
    with SessionLocal() as db:
        log = db.scalars(select(ChatLog).order_by(ChatLog.id.desc())).first()
        assert log.error == "gpu_unavailable" and log.answer == rag_real.GPU_DOWN_TEXT
        assert set(log.timings) == {"first_token_s", "total_s"}, log.timings  # 임베딩에서 실패: 끝난 단계 없음

# 2. 서식 버튼은 LLM이 forms로 고르고 본문에도 인용한 서식 청크만. 인용만 됐거나 서식이 아니면 버튼 없음
done = run("민원 신청 방법", ["회원가입 후 신청합니다[1].", '@@META {"type": "answer", "forms": [2]}'])[-1][1]
assert done["actions"] == [], done  # forms에 있지만 본문에 인용 안 됨
done = run("항만공사가 뭐하는 곳이야", ["항만을 운영합니다[1]. 신고서도 있습니다[2].", '@@META {"type": "answer"}'])[-1][1]
assert done["actions"] == [], done  # 서식을 인용했지만 고르지 않음 (설명용 인용)
done = run("민원 신청 방법", ["회원가입 후 신청합니다[1].", '@@META {"type": "answer", "forms": [1, "2", true]}'])[-1][1]
assert done["actions"] == [], done  # [1]은 서식 청크가 아님, 숫자가 아닌 값은 무시

# 2-1. 근거에 Port-MIS가 없으면 LLM이 골라도 버튼을 붙이지 않는다
other = [{"chunk": form | {"chunk_id": "f1"}, "score": 0.6}]
done = run("서식 있나요?", ["서식이 있습니다[1].", '@@META {"type": "answer", "actions": ["port_mis"], "forms": [1]}'], hits=other)[-1][1]
assert [a["type"] for a in done["actions"]] == ["download"], done["actions"]
# 법령 서식(scripts/27): 버튼 이름은 법령 이름이 아니라 서식 이름
law_form = form | {"chunk_id": "lf1", "title": "선박입출항법 시행규칙", "form_title": "내항선 출입 신고서",
                   "text": "[별지 제1호서식] 내항선 출입 신고서\n온라인 신청: 항만운영정보시스템(Port-MIS)에서도 신청할 수 있습니다."}
done = run("출입 신고서 어디서 받아요?", ["내항선 출입 신고서를 씁니다[1].", '@@META {"type": "answer", "actions": ["port_mis"], "forms": [1]}'],
           hits=[{"chunk": law_form, "score": 0.6}])[-1][1]
assert [a["label"] for a in done["actions"]] == ["내항선 출입 신고서(HWP)", "Port-MIS 열기"], done["actions"]
# 그 서식을 인용하면 LLM이 port_mis를 고르지 않아도 Port-MIS 링크 (w01). 인용하지 않으면 붙이지 않는다
done = run("출입 신고서 어디서 받아요?", ["국가법령정보센터에서 받습니다[1].", '@@META {"type": "answer", "actions": [], "forms": []}'],
           hits=[{"chunk": law_form, "score": 0.6}])[-1][1]
assert [a["label"] for a in done["actions"]] == ["Port-MIS 열기"], done["actions"]
# 본문이 Port-MIS를 빠뜨렸으면 안내 한 문장을 덧붙인다 (그 서식 번호로). 이미 말했으면 덧붙이지 않는다
ev = run("출입 신고서 어디서 받아요?", ["국가법령정보센터에서 받습니다[1].", '@@META {"type": "answer", "actions": [], "forms": []}'],
         hits=[{"chunk": law_form, "score": 0.6}])
assert text_of(ev) == "국가법령정보센터에서 받습니다[1]." + rag_real.PORT_MIS_NOTE.format(n=1), text_of(ev)
ev = run("출입 신고서 어디서 받아요?", ["Port-MIS에서도 신청할 수 있습니다[1].", '@@META {"type": "answer", "actions": [], "forms": []}'],
         hits=[{"chunk": law_form, "score": 0.6}])
assert text_of(ev) == "Port-MIS에서도 신청할 수 있습니다[1].", text_of(ev)
# "작성할 서식: [2]" 줄(지시문 요약을 옮겨 적은 것)은 화면에 나가지 않고 인용으로 세지 않는다 (h11)
ev = run("배후단지 입주 순서는?", ["입주 절차는 다음과 같습니다[1].\n", "\n작성할 서식: [2]\n", '@@META {"type": "answer", "actions": [], "forms": [2]}'],
         hits=[{"chunk": form | {"chunk_id": "f4"}, "score": 0.6}, {"chunk": form | {"chunk_id": "f3"}, "score": 0.6}])
assert text_of(ev).strip() == "입주 절차는 다음과 같습니다[1]." and not [a for a in ev[-1][1]["actions"] if a["type"] == "download"], ev
done = run("출입 신고서 어디서 받아요?", ["다른 근거입니다[2].", '@@META {"type": "answer", "actions": [], "forms": []}'],
           hits=[{"chunk": law_form, "score": 0.6}, {"chunk": form | {"chunk_id": "f2"}, "score": 0.6}])[-1][1]
assert "Port-MIS 열기" not in [a["label"] for a in done["actions"]], done["actions"]

# 2-3. 정리 줄 항목을 본문 줄로 따로 적어도("forms: [1]") 화면에 나가지 않고, 뒤의 @@META를 읽는다. 중국식 마침표는 바꾼다
ev = run("서식", ["서식이 있습니다[2]。\n", "forms: [2]\n", '@@META {"type": "answer", "forms": [2]}'])
assert text_of(ev) == "서식이 있습니다[2].", repr(text_of(ev))
assert [a["type"] for a in ev[-1][1]["actions"]] == ["download"], ev[-1][1]
assert prompt.parse_meta(' {"type": "clarify", "options": ["a", "b"]} 뒤에 글').kind == "clarify"
assert prompt.parse_meta(" [1, 2]").kind == "answer"
# 실제 Qwen 출력 (10/10 a13·w01): 번호를 문자로, 같은 항목을 두 번 → 서식 버튼이 사라지던 경우
assert prompt.parse_meta(' {"type": "answer", "actions": [], "forms": ["1"]}').forms == [1]
assert prompt.parse_meta(' {"type": "answer", "forms": [1], "forms": ["1"]}').forms == [1]
assert prompt.parse_meta(' {"type": "answer", "actions": ["port_mis"], "forms": [1], "forms": []}').forms == [1]
assert prompt.parse_meta(' {"type": "answer", "forms": [true, "x", 2]}').forms == [2]
assert prompt.parse_meta(' {"type": "unknown", "type": "answer"}').kind == "unknown"

# 2-4. 날짜를 물었는데 답에 날짜·요일·숫자가 없으면 끝에 안내 + 대표전화. 날짜가 있으면 붙이지 않는다
ev = run("입주기업 모집 가장 최근이 언제야?", ["모집 절차는 모집, 선정, 계약 순입니다[1].", '@@META {"type": "answer"}'])
assert text_of(ev).endswith(rag_real.DATE_NOTE) and ev[-1][1]["actions"][-1]["label"] == "여수광양항만공사 대표전화"
ev = run("홍보관은 언제 열어요?", ["매주 월~금요일에 엽니다[1].", '@@META {"type": "answer"}'])
assert rag_real.DATE_NOTE not in text_of(ev)
assert not rag_real.missing_date("며칠 안에 내야 해요?", "출항일로부터 7일 이내[1]")
assert not rag_real.missing_date("서류가 뭐예요?", "신청서를 냅니다[1]")
assert rag_real.missing_date("모집 언제야?", "절차입니다[1].\n\n1. 입주기업 모집\n2. 우선협상 대상자 선정")  # 목록 번호는 날짜가 아님

# 2-2. 선택지 없는 되묻기는 일반 답변으로 본다
assert run("민원 신청", ["답[1]", '@@META {"type": "clarify", "options": []}'])[-1][1]["answer_type"] == "answer"

# 3. 되묻기: 선택지는 clarify일 때만, 버튼 없음
done = run("사용료가 얼마인가요?", ["어느 시설인가요?\n", '@@META {"type": "clarify", "options": ["부두", "체육시설"], "actions": ["port_mis"]}'])[-1][1]
assert done["answer_type"] == "clarify" and [o["label"] for o in done["options"]] == ["부두", "체육시설"] and done["actions"] == []

# 4. 정리 줄이 없거나 깨지면 일반 답변 (본문은 그대로)
ev = run("민원 신청 방법", ["회원가입 후 ", "신청합니다[1]."])
assert ev[-1][1]["answer_type"] == "answer" and text_of(ev) == "회원가입 후 신청합니다[1]."
assert run("민원 신청 방법", ["답[1]", "@@META {깨짐"])[-1][1]["answer_type"] == "answer"

# 5. 1위 점수가 기준보다 낮으면 LLM을 부르지 않고 unknown, 근거 없음
n = len(calls["chat"])
ev = run("오늘 날씨 어때?", ["부르면 안 됨"], hits=[{"chunk": html_text, "score": 0.40}])
assert ev[-1][1]["answer_type"] == "unknown" and ev[-2][1] == [] and len(calls["chat"]) == n
assert text_of(ev) == rag_real.UNKNOWN_TEXT
with SessionLocal() as db:  # 생성 전에 끝남: 임베딩·검색(앞 질문이 없어 재검색 없음)만
    assert set(db.scalars(select(ChatLog).order_by(ChatLog.id.desc())).first().timings) == {"embed_s", "search_s", "first_token_s", "total_s"}
assert run("x", ["부르면 안 됨"], hits=[])[-1][1]["answer_type"] == "unknown"
# 점수가 낮아도 질문의 영문 용어가 근거에 그대로 있으면 LLM이 판단한다 (의미 검색이 약어 질문에 약함)
term = [{"chunk": html_text | {"text": "Port-MIS란 해운항만물류정보시스템을 말한다."}, "score": 0.41}]
n = len(calls["chat"])
assert run("Port-MIS가 뭐예요?", ["정보시스템입니다[1].", '@@META {"type": "answer"}'], hits=term)[-1][1]["answer_type"] == "answer"
assert len(calls["chat"]) == n + 1
assert run("BTS 멤버 알려줘", ["부르면 안 됨"], hits=term)[-1][1]["answer_type"] == "unknown"
# LLM이 근거로 답할 수 없다고 판단하면 근거·링크 대신 대표전화만 보여준다 (조기 판단도 같음)
MAIN = {"type": "contact", "label": "여수광양항만공사 대표전화", "url": None, "phone": "061-797-4400",
        "note": "담당 부서를 모를 때", "source_ref": None}
ev = run("부산항 운영사는?", ["확인이 어렵습니다.", '@@META {"type": "unknown", "actions": ["port_mis"]}'])
assert ev[-1][1]["answer_type"] == "unknown" and ev[-2][1] == [] and ev[-1][1]["actions"] == [MAIN], ev[-1][1]
assert run("오늘 날씨", ["부르면 안 됨"], hits=[{"chunk": html_text, "score": 0.40}])[-1][1]["actions"] == [MAIN]

# 답에서 인용한 문서에 담당 연락처가 있으면 연락처 버튼 (contacts.json, 같은 이름·번호는 한 번만). 되묻기는 없음
lost = [{"chunk": form | {"chunk_id": "g1", "doc_id": "YGPA-022", "title": "출입증분실경위서"}, "score": 0.7},
        {"chunk": form | {"chunk_id": "g2", "doc_id": "YGPA-025", "title": "항만상시출입증발급신청서"}, "score": 0.6}]
acts = run("출입증 분실", ["경위서를 냅니다[1][2].", '@@META {"type": "answer", "forms": [1]}'], hits=lost)[-1][1]["actions"]
assert [(a["type"], a["label"], a.get("phone")) for a in acts] == [
    ("download", "출입증분실경위서(HWP)", None),
    ("contact", "항만출입증 담당자 (광양)", "061-797-4434"), ("contact", "항만출입증 담당자 (여수)", "061-692-4336")], acts
assert run("출입증", ["어떤 출입증인가요?", '@@META {"type": "clarify", "options": ["발급", "연장"]}'],
           hits=lost)[-1][1]["actions"] == []

# 6. 생성 도중 실패 → error 이벤트 (done 없음), 오류 로그
ev = run("민원 신청 방법", ["회원가입", RuntimeError("터널 끊김")])
assert ev[-1][0] == "error" and "done" not in [e for e, _ in ev]

# 7. 짧은 답(선택지)은 앞 질문을 붙여 검색, 긴 질문은 그대로
run("체육시설", ['답[1]\n@@META {"type": "answer"}'], history=[
    {"role": "user", "content": "사용료가 얼마인가요?"}, {"role": "assistant", "content": "어느 시설인가요?"}])
assert calls["embed"][-1] == "사용료가 얼마인가요?\n체육시설", calls["embed"][-1]
assert "사용료가 얼마인가요?\n(앞 질문에 대한 사용자의 선택: 체육시설)" in calls["chat"][-1][-1]["content"]
# 앞 답이 되묻기가 아니면 '이어지는 질문'으로 붙인다 (h26)
run("담당 부서가 어디야?", ['답[1]\n@@META {"type": "answer"}'], history=[
    {"role": "user", "content": "입주기업 모집 가장 최근이 언제야?"},
    {"role": "assistant", "content": "확인한 공식 자료만으로는 답을 확정하기 어렵습니다."}])
assert "입주기업 모집 가장 최근이 언제야?\n(이어지는 질문: 담당 부서가 어디야?)" in calls["chat"][-1][-1]["content"]

# 7-1-1. 긴 질문이라도 혼자서 근거가 약하면 앞 질문을 붙여 다시 찾고, 그래야 근거가 잡히면 이어지는 질문으로 답한다
weak = [h | {"score": 0.4} for h in HITS]
follow = [{"role": "user", "content": "출입 신고서는 어디서 볼 수 있어?"}, {"role": "assistant", "content": "관리청에 제출합니다[1]."}]
ev = run("이 사이트에서 서식을 얻을 수 없는거야?", ['답[1]\n@@META {"type": "answer"}'],
         hits=lambda q: HITS if "출입 신고서" in q else weak, history=follow)
assert calls["embed"][-2:] == ["이 사이트에서 서식을 얻을 수 없는거야?", "출입 신고서는 어디서 볼 수 있어?\n이 사이트에서 서식을 얻을 수 없는거야?"]
assert "(이어지는 질문: 이 사이트에서 서식을 얻을 수 없는거야?)" in calls["chat"][-1][-1]["content"]
assert ev[-1][1]["answer_type"] == "answer"
# 붙여도 약하면 LLM 없이 확인 불가
n_chat = len(calls["chat"])
ev = run("오늘 여수 날씨 어때요 알려 주세요?", ["안 불림"], hits=weak, history=follow)
assert ev[-1][1]["answer_type"] == "unknown" and len(calls["chat"]) == n_chat

# 7-2. 근거에 '※ … 제한' 공지가 있으면 질문 옆에 짚어 준다 (없으면 붙이지 않는다)
notice = [{"chunk": html_text | {"chunk_id": "n1", "text": "※ 경보 해제 시까지 예약이 제한됩니다.\n예약 안내"}, "score": 0.7}]
run("홍보관 예약", ['답[1]\n@@META {"type": "answer"}'], hits=notice)
assert '(주의: 근거 [1]에 이용 제한 공지가 있습니다 — "※ 경보 해제 시까지 예약이 제한됩니다."' in calls["chat"][-1][-1]["content"]
run("민원 신청", ['답[1]\n@@META {"type": "answer"}'])
assert "주의:" not in calls["chat"][-1][-1]["content"]

# 7-3. 근거에 없는 연락처는 가리고, 근거에 글자 그대로 있는 것은 둔다 (조각이 나뉘어 와도)
phone = [{"chunk": html_text | {"chunk_id": "p1", "text": "문의: 061-797-4550, play@ygpm.co.kr"}, "score": 0.7}]
ev = run("문의처", ["문의는 061-797-", "4550 또는 play@ygpm.co.kr[1]. 다른 번호 010-1234-5678, ",
                   "https://fake.example.com 참고[1].", '\n@@META {"type": "answer"}'], hits=phone)
t = text_of(ev)
assert "061-797-4550" in t and "play@ygpm.co.kr[1]." in t, t
assert "010-1234-5678" not in t and "fake.example" not in t and t.count(prompt.MASK) == 2, t

# 7-4. 근거 개수를 넘는 번호는 지우고(조각이 나뉘어 와도), 맞는 번호·[별지3]·[] 같은 글자는 둔다
ev = run("Port-MIS 뜻", ["정보시스템입니다[2", "0]. 서식은 〔별지3〕과 [별지4], [] 참고[1]", "[2].", '\n@@META {"type": "answer"}'])
assert text_of(ev) == "정보시스템입니다. 서식은 〔별지3〕과 [별지4], [] 참고[1][2].\n", repr(text_of(ev))
f = prompt.CitationFilter(5)
assert f.feed("끝[") + f.flush() == "끝["

# 7-1. 본문이 확인 불가 문구인데 정리 줄이 answer면 unknown으로 고친다
ev = run("운임 얼마예요?", ["확인한 공식 자료만으로는 답을 확정하기 어렵습니다.", '@@META {"type": "answer"}'])
assert ev[-1][1]["answer_type"] == "unknown" and ev[-2][1] == []
assert rag_real.search_query([Message(role="user", content="항만시설 사용 신청은 어떻게 하나요?")]) == "항만시설 사용 신청은 어떻게 하나요?"

# 8. 표식 거르기 단위 확인: 표식과 비슷하지만 아닌 글자는 그대로 내보낸다
f = prompt.MetaFilter()
assert f.feed("이메일 @") == "이메일 " and f.feed("표시") == "@표시" and f.flush() == ""
assert prompt.violations("자세한 건 https://x.kr 또는 061-123-4567 [3]", 2) == ["url_or_phone", "bad_citation"]
assert prompt.violations("정상 답변[1][2]", 2) == []
assert prompt.violations("Port-MIS로 신고합니다[port_mis].", 2) == ["action_name"]


def filtered(pieces):
    f = prompt.RuleLineFilter()
    return "".join(f.feed(p) for p in pieces) + f.flush()


# 구분선 줄은 조각이 나뉘어 와도 지우고, "- 목록"·문장 안의 ---·굵게는 그대로 둔다
assert filtered(["요약[1].\n\n", "-", "--", "\n", "1. 항목[1]\n", "- 세부\n", "**굵게**[2]\n", "___"]) == \
    "요약[1].\n\n1. 항목[1]\n- 세부\n**굵게**[2]\n"
assert filtered(["a --- b\n", "  - - -  \n", "끝"]) == "a --- b\n끝"
ev = run("민원 신청 방법", ["회원가입 후 신청합니다[1].\n\n---\n", '@@META {"type": "answer"}'])
assert "---" not in text_of(ev) and text_of(ev).startswith("회원가입"), text_of(ev)

# 9. 설정이 없으면 오류 이벤트 (조용히 mock으로 넘어가지 않는다)
os.environ.pop("GPU_URL", None)
body = c.post("/chat", json={"messages": [{"role": "user", "content": "민원 신청"}]}).text
assert "event: error" in body

# 10. 기한이 지난 한시 조항은 근거 머리에 표시한다 (지시문 9번). 아직 남은 기한·없는 날짜는 표시하지 않는다
from datetime import date  # noqa: E402
text = "(11)2024년 12월 31일까지 광양항에 입출항하는 선박\n(12)2030년 1월 1일까지 …\n(13)2024년 2월 30일까지"
assert prompt.expired_until(text, today=date(2026, 10, 3)) == ["2024년 12월 31일까지"]
fee = dict(form, chunk_kind="table", section_titles=["【별표 2】 감면"], text=text)
assert "기한 지난 조항 있음(2024년 12월 31일까지 — 오늘 " in prompt.evidence([{"chunk": fee, "score": 0.7}])
assert "기한 지난" not in prompt.evidence([{"chunk": html_text, "score": 0.7}])

# 11. "[근거]에 … 포함되어 있지 않습니다"는 확인 불가로 본다 (u02). 보통 답은 해당 없음
assert prompt.NO_EVIDENCE.search("[근거]에 부산항 신항 컨테이너 터미널 운영사에 대한 정보는 포함되어 있지 않습니다.")
assert not prompt.NO_EVIDENCE.search("접안료 및 정박료의 최저액은 3,000원입니다[1].")
assert not prompt.NO_EVIDENCE.search("[근거]에 따르면 일정 규모 이상의 선박은 예선을 사용하도록 의무화되어 있습니다[1].")  # l04
assert prompt.NO_EVIDENCE.search("확인한 공식 자료에 부산항 신항 운영사에 대한 정보는 포함되어 있지 않습니다.")
assert not prompt.NO_EVIDENCE.search("확인한 공식 자료만으로는 답을 확정하기 어렵습니다.")

# 11-1. "[근거]" 이름표는 화면에 내보내기 전에 바꾼다 (조각 경계에 걸쳐도)
f = prompt.EvidenceWordFilter()
assert "".join([f.feed("["), f.feed("근"), f.feed("거]에 따르면 [1]"), f.flush()]) == "확인한 공식 자료에 따르면 [1]"
f = prompt.EvidenceWordFilter()
assert f.feed("목록 [") + f.feed("근") + f.flush() == "목록 [근"
ev = run("신항 운영사는?", ["[근거]에 신항 운영사 정보는 포함되어 있지 않습니다.", '@@META {"type": "answer"}'])
shown = text_of(ev)
assert "[근거]" not in shown and "확인한 공식 자료에" in shown and ev[-1][1]["answer_type"] == "unknown"

# 11-2. 다른 항만만 묻는 질문은 LLM을 부르지 않고 확인 불가 (u02). 여수·광양과 비교하는 질문은 그대로
assert rag_real.other_port_only("부산항 신항 컨테이너 터미널 운영사는 어디예요?")
assert rag_real.other_port_only("인천항 사용료 알려줘")
assert not rag_real.other_port_only("부산항과 광양항 물동량 비교해줘")
assert not rag_real.other_port_only("광양항 사용료 알려줘")
ev = run("부산항 신항 운영사는?", ["이 줄은 나오면 안 됨"])
assert ev[-1][1]["answer_type"] == "unknown" and "이 줄은" not in text_of(ev)

# 12. 한글이 없는 질문에만 언어 안내를 붙인다 (t24)
def last_user(question):
    return prompt.build_messages([Message(role="user", content=question)], [{"chunk": html_text, "score": 0.7}])[-1]["content"]
assert prompt.FOREIGN_NOTE in last_user("How do I get a port access pass?")
assert prompt.FOREIGN_NOTE not in last_user("출입증 발급 신청은 어디서 하나요?")

# 13. 대상이 한정된 문서(통과선박 지침·신청서)는 질문에 '통과'가 있을 때만 검색 후보
assert search.excluded_docs("입항 절차를 알려주세요.") == ["YGPA-028", "YGPA-030"]
assert search.excluded_docs("통과선박으로 인정받으려면?") == []
# 선박 '출입 신고'를 물으면 사람·차량 출입증 서식은 후보에서 뺀다 (r10). 출입증을 함께 말하면 그대로 둔다
assert set(search.PASS_FORMS) <= set(search.excluded_docs("출입 신고서의 구체적인 서식은 따로 볼 수 없는건가?"))
assert set(search.PASS_FORMS) <= set(search.excluded_docs("외항선 출입신고서 양식은 어디서 받아요?"))
assert not set(search.PASS_FORMS) & set(search.excluded_docs("출입증을 잃어버렸는데 어떻게 재발급 받나요?"))
assert not set(search.PASS_FORMS) & set(search.excluded_docs("출입증 말고 선박 출입 신고서는요?"))

# 14. 답변 전 판정(RAG_GATE): 판정 모델(gate-llm)이 없음이면 확인 불가 + 대표전화, 판정이 실패하면 판정 없이 답한다
import asyncio  # noqa: E402

from app import gate  # noqa: E402


def verdict(*pieces):
    async def f(messages, max_tokens, temperature, model=gpu.LLM_MODEL):
        assert model == gate.MODEL
        assert messages[0]["content"] == gate.SYSTEM and "[근거]\n[1]" in messages[1]["content"]
        for p in pieces:
            if isinstance(p, Exception):
                raise p
            yield p
    return f


os.environ.pop("RAG_GATE_RULE", None)  # 셸에 남은 실험 값이 기본 지시문 시험을 흔들지 않게
msgs = [Message(role="user", content="해상 운임은 얼마예요?")]
for pieces, expected in ((["없", "음"], False), (["있음"], True), ([gpu.GpuError("생성 실패 502")], True)):
    with patch.object(gpu, "chat_stream", verdict(*pieces)):
        assert asyncio.run(gate.answerable(msgs, HITS)) is expected, pieces

# 실험 스위치 RAG_GATE_RULE: strict면 대상·항목 지시문, 그 밖의 값·기본은 지금 지시문 그대로
assert gate.build(msgs, HITS)[0]["content"] == gate.SYSTEM
for value, expected in (("strict", gate.STRICT), ("STRICT", gate.STRICT), ("off", gate.SYSTEM), ("엉뚱한 값", gate.SYSTEM)):
    with patch.dict(os.environ, {"RAG_GATE_RULE": value}):
        assert gate.build(msgs, HITS)[0]["content"] == expected, value
assert gate.STRICT != gate.SYSTEM and "있음" in gate.STRICT and "없음" in gate.STRICT

os.environ["RAG_GATE"] = "on"
def judge(ok, delay=0.0):
    async def f(messages, hits, follow_up=False):
        await asyncio.sleep(delay)
        return ok
    return f


# 판정과 생성은 함께 시작한다. 없음이면 생성한 답은 화면에 하나도 나가지 않는다 (판정이 늦어도)
for delay in (0.0, 0.05):
    with patch.object(gate, "answerable", judge(False, delay)):
        ev = run("해상 운임은 얼마예요?", ["버려질 ", "답 [1]"])
    assert ev[-1][1]["answer_type"] == "unknown" and ev[-1][1]["actions"][0]["type"] == "contact" and ev[-2][1] == []
    assert text_of(ev) == rag_real.UNKNOWN_TEXT, text_of(ev)
    with SessionLocal() as db:  # 판정이 막아도 판정·생성 시간은 남는다
        assert {"gate_s", "llm_s"} <= set(db.scalars(select(ChatLog).order_by(ChatLog.id.desc())).first().timings)
# 판정에 넘기는 근거는 기본으로 답변과 같은 길이, gate.CHARS를 정하면 그만큼만 (실험용)
long_hits = [{**HITS[0], "chunk": {**HITS[0]["chunk"], "text": "가" * 2000}}]
assert gate.CHARS is None and "가" * 2000 in gate.build(msgs, long_hits)[1]["content"]
with patch.object(gate, "CHARS", 400):
    assert "가" * 400 + " …(이하 생략)" in gate.build(msgs, long_hits)[1]["content"]
# 있음이면 판정 전에 모아 둔 조각부터 순서대로 전부 나간다 (생성이 판정보다 먼저 끝나도)
with patch.object(gate, "answerable", judge(True, 0.05)):
    ev = run("부두 사용료는요?", ["첫 ", "조각 ", "끝 [1]"])
assert text_of(ev) == "첫 조각 끝 [1]" and ev[-1][1]["answer_type"] == "answer"


async def slow_pieces():
    for p in ("가", "나", "다"):
        await asyncio.sleep(0.02)
        yield p


async def collect(ok, delay):
    return [p async for p in gate.hold(slow_pieces(), lambda: judge(ok, delay)(None, None))]

assert asyncio.run(collect(True, 0.03)) == ["가", "나", "다"]  # 판정이 생성 중간에 나와도 빠짐·중복 없음
assert asyncio.run(collect(True, 0.0)) == ["가", "나", "다"]
for delay in (0.0, 0.01, 0.03):  # 0.0: 첫 조각을 받는 중에 판정이 나옴 → 받던 조각을 취소하고 스트림을 닫아야 한다
    try:
        asyncio.run(collect(False, delay))
        raise AssertionError("Blocked가 나야 함")
    except gate.Blocked:
        pass
del os.environ["RAG_GATE"]

# 15. 다국어 (V3): 고정 문구·대표전화·Port-MIS 버튼은 질문 언어로, 부서·서식 이름은 한국어 그대로
from app import lang
assert lang.detect("출입증 발급 신청은 어디서 하나요?") == "ko"
assert lang.detect("Port-MIS가 뭐예요?") == "ko"            # 영문 약어 + 한국어
assert lang.detect("How do I get a 출입증?") == "en"         # 영어 + 한국어 단어 하나
assert lang.detect("麗水事業所の電話番号を教えてください") == "ja"
assert lang.detect("丽水光阳港湾公社的组织结构是怎样的?") == "zh"
assert lang.detect("Port-MIS") is None and lang.detect("1") is None and lang.detect("네") is None
assert lang.of_messages([Message(role="user", content="How do I get a port access pass?"),
                         Message(role="assistant", content="Which one?"), Message(role="user", content="1")]) == "en"
assert lang.of_messages([Message(role="user", content="TEU")]) == "ko"
assert search.is_foreign("How do I get a 출입증?") and not search.is_foreign("Port-MIS가 뭐예요?")
assert search.chunk_languages("How do I get a port access pass?") == ["ko", "en"]
assert search.chunk_languages("Port-MIS가 뭐예요?") == ["ko"]
assert search.chunk_languages("麗水事業所の電話番号を教えてください") == ["ko", "ja"]
assert set(search.chunk_languages("丽水光阳港湾公社的组织结构是怎样的?")) == {"ko", "zh", "ja"}
assert prompt.FOREIGN_NOTE in last_user("How do I get a 출입증?")
assert prompt.FOREIGN_NOTE not in last_user("TEU")

ev = run("What is the weather today?", ["부르면 안 됨"], hits=[{"chunk": html_text, "score": 0.40}])
assert text_of(ev) == lang.TEXT["unknown"]["en"], text_of(ev)
main = ev[-1][1]["actions"]
assert [(a["label"], a["phone"]) for a in main] == [("Yeosu Gwangyang Port Authority (main line)", "061-797-4400")], main
ev = run("今日の天気はどうですか?", ["부르면 안 됨"], hits=[{"chunk": html_text, "score": 0.40}])
assert text_of(ev) == lang.TEXT["unknown"]["ja"] and ev[-1][1]["actions"][0]["label"] == "麗水光陽港湾公社 代表電話"
for failure in (httpx.ConnectError("down"),):
    async def down(text, failure=failure):
        raise failure
    ev = run("丽水港的客运码头在哪里?", ["안 불림"], embed=down)
    assert text_of(ev) == lang.TEXT["gpu_down"]["zh"] and ev[-1][1]["actions"][0]["label"] == "丽水光阳港湾公社 代表电话"
ev = run("Where do I get the entry report form?", ["You get it from the national law center[1].", '@@META {"type": "answer", "actions": [], "forms": []}'],
         hits=[{"chunk": law_form, "score": 0.7}])
assert text_of(ev).endswith(lang.TEXT["port_mis_note"]["en"].format(n=1)), text_of(ev)
assert [a["label"] for a in ev[-1][1]["actions"]] == ["Open Port-MIS"], ev[-1][1]["actions"]
# 화면에서 고른 언어(hint)는 질문만으로 판단이 안 될 때만: "TEU"만 쳐도 영어 화면이면 영어
assert lang.of_messages([Message(role="user", content="TEU")], "en") == "en"
assert lang.of_messages([Message(role="user", content="TEU 뜻이 뭐예요?")], "en") == "ko"  # 질문 언어 우선
assert lang.of_messages([Message(role="user", content="TEU")], "fr") == "ko"  # 모르는 값은 무시
assert lang.of_messages([Message(role="user", content="港湾施設使用料")], "ja") == "ja"  # 한자만: 일본어 화면이면 일본어
assert lang.of_messages([Message(role="user", content="港湾施設使用料")]) == "zh"
assert lang.of_messages([Message(role="user", content="港湾施設使用料はいくらですか")], "zh") == "ja"  # 가나가 있으면 일본어
ja_note = prompt.build_messages([Message(role="user", content="港湾施設使用料")], [{"chunk": html_text, "score": 0.7}], language="ja")[-1]["content"]
assert "Answer in Japanese" in ja_note
async def down_en(text):
    raise httpx.ConnectError("down")
with patch.object(gpu, "embed", down_en):
    body = c.post("/chat", json={"messages": [{"role": "user", "content": "TEU"}], "language": "en"}).text
assert lang.TEXT["gpu_down"]["en"].split(",")[0] in body, body[:300]
assert c.post("/chat", json={"messages": [{"role": "user", "content": "TEU"}], "language": "xx"}).status_code == 422
korean = prompt.build_messages([Message(role="user", content="TEU")], [{"chunk": html_text, "score": 0.7}], language="en")[-1]["content"]
assert prompt.FOREIGN_NOTE in korean
# 한국어 질문은 그대로
ev = run("오늘 날씨 어때?", ["부르면 안 됨"], hits=[{"chunk": html_text, "score": 0.40}])
assert text_of(ev) == rag_real.UNKNOWN_TEXT and ev[-1][1]["actions"][0]["label"] == "여수광양항만공사 대표전화"

# 16. 법령 근거 표시 (RAG_LAW_NOTE, 기본 off): 법령·고시 조문 근거 머리에 '일반 기준' 표시를 붙이고 질문 옆에서 한 번 짚는다.
#     법령 서식(내려받을 서식)과 YGPA 자료에는 붙이지 않는다
law = dict(pdf_article, doc_id="LAW-001", chunk_id="l1", title="항만법", text='제2조(정의) 이 법에서 사용하는 용어의 뜻은 다음과 같다.')
law_form = dict(form, doc_id="LAW-008", chunk_id="lf1")
mixed = [{"chunk": law, "score": 0.7}, {"chunk": html_text, "score": 0.6}, {"chunk": law_form, "score": 0.5}]
def user_part(hits):
    return prompt.build_messages([Message(role="user", content="광양항에는 어떤 항만시설이 있나요?")], hits)[-1]["content"]
assert prompt.LAW_FLAG not in user_part(mixed) and "법령·고시 근거" not in user_part(mixed)  # 기본은 끔
os.environ["RAG_LAW_NOTE"] = "on"
heads = [line for line in prompt.evidence(mixed).splitlines() if line.startswith(("[1]", "[2]", "[3]"))]
assert [prompt.LAW_FLAG in h for h in heads] == [True, False, False], heads
assert "(주의: 법령·고시 근거 [1] — " in user_part(mixed)
assert "(주의: 법령·고시 근거 [1][2] — " in user_part([mixed[0], {"chunk": dict(law, chunk_id="l2"), "score": 0.6}])
assert "법령·고시 근거" not in user_part([mixed[1], mixed[2]])  # 법령 조문이 없으면 짚지 않는다
del os.environ["RAG_LAW_NOTE"]

# 17. 정의 조문 범위 (RAG_DEF_SCOPE, 기본 off): 뜻을 묻지 않는 한국어 질문에는 법령 '제n조(정의)' 조문을 검색 후보에서 뺀다
assert search.is_definition(law) and search.is_definition(dict(law, text="제2조(정의)\n① 이 법에서 …", parent_chunk_id="l1"))
assert not search.is_definition(dict(law, text="제3조(항만의 구분) 항만은 …"))
assert not search.is_definition(dict(pdf_article, text="제2조(정의) 이 규정에서 …"))  # YGPA 규정은 대상이 아님
for q in ("도선사가 뭐예요?", "보안등급이란 무엇인가요?", "배출규제해역이 무슨 뜻이에요?", "위험물취급자는 누구를 말하나요?",
          "검수사는 뭐 하는 사람이에요?", "항만시설의 정의가 궁금합니다"):
    assert search.asks_definition(q), q
for q in ("여수광양항에서 일하는 도선사는 몇 명인가요?", "지금 광양항 보안등급은 몇 단계예요?", "광양항에는 어떤 항만시설이 있나요?",
          "항만구역 안에 공공시설은 뭐가 있어요?"):
    assert not search.asks_definition(q), q
assert not search.skip_definitions("광양항에는 어떤 항만시설이 있나요?")  # 기본은 끔
os.environ["RAG_DEF_SCOPE"] = "on"
assert search.skip_definitions("광양항에는 어떤 항만시설이 있나요?")
assert not search.skip_definitions("도선사가 뭐예요?")
assert not search.skip_definitions("What port facilities are there in Gwangyang?")  # 외국어 질문은 판단하지 않고 그대로
assert not search.skip_definitions("")
del os.environ["RAG_DEF_SCOPE"]

# 18~22. 인용 구절 대조 (RAG_QUOTE, 기본 off): 확인된 구절이 있는 근거 번호의 줄만 남기고 번호를 다시 매긴다
META = '@@META {"type": "answer", "options": [], "actions": [], "forms": %s, "quotes": %s}'
# 각 근거 글에 있는 구절. Q2: 서식 청크의 "표 밖 안내:" 줄은 LLM에 가는 글(evidence_text)에서 빠지므로 남는 줄에서 고른다
Q1, Q2 = "Port-MIS로 신고", "【별지 제3호 서식】"
assert Q2 in prompt.evidence_text(form, prompt.CHUNK_CHARS)

# 18. 구절 대조: 확인된 번호만 남고, 출처도 그것만
with patch.dict(os.environ, {"RAG_QUOTE": "on"}):
    ev = run("선박제원 신고는?", ["Port-MIS로 신고합니다[1].\n\n1. 신고서 작성[2]\n", META % ("[]", json.dumps({"1": Q1}, ensure_ascii=False))])
assert text_of(ev) == "Port-MIS로 신고합니다[1].", text_of(ev)
assert [s["chunk_id"] for s in ev[-2][1]] == ["h1"] and ev[-1][1]["answer_type"] == "answer"
assert len([1 for e, _ in ev if e == "token"]) == 1  # 모았다가 한 번에

# 19. 번호 다시 매기기: [2]만 남으면 [1]이 되고 서식 버튼도 1을 가리킨다
with patch.dict(os.environ, {"RAG_QUOTE": "on"}):
    ev = run("선박제원 신고서는?", ["신고서를 작성합니다[2].\n", META % ("[2]", json.dumps({"2": Q2}, ensure_ascii=False))])
assert text_of(ev).startswith("신고서를 작성합니다[1].") and "[2]" not in text_of(ev)  # 서식에 따라 Port-MIS 안내가 덧붙을 수 있다
assert [s["chunk_id"] for s in ev[-2][1]] == ["f1"]
assert [(a["type"], a.get("source_ref")) for a in ev[-1][1]["actions"] if a["type"] == "download"] == [("download", 1)]

# 20. 확인된 구절이 없으면 확인 불가
with patch.dict(os.environ, {"RAG_QUOTE": "on"}):
    ev = run("선박제원 신고는?", ["지어낸 답입니다[1].\n", META % ("[]", '{"1": "근거에 없는 구절입니다"}')])
assert ev[-1][1]["answer_type"] == "unknown" and ev[-2][1] == [] and text_of(ev) == rag_real.UNKNOWN_TEXT

# 21. 정리 줄이 깨지면 그대로 통과
with patch.dict(os.environ, {"RAG_QUOTE": "on"}):
    ev = run("선박제원 신고는?", ["Port-MIS로 신고합니다[1].\n\n1. 신고서 작성[2]\n", '@@META {"type": "answ'])
assert "[2]" in text_of(ev) and [s["chunk_id"] for s in ev[-2][1]] == ["h1", "f1"]

# 22. 되묻기는 구절 없이 통과
with patch.dict(os.environ, {"RAG_QUOTE": "on"}):
    ev = run("신고", ["어느 신고를 말씀하시나요?\n", '@@META {"type": "clarify", "options": ["입항 신고", "출항 신고"], "actions": [], "forms": [], "quotes": {}}'])
assert ev[-1][1]["answer_type"] == "clarify" and len(ev[-1][1]["options"]) == 2

# 23. 문서 통째 읽기: 더한 근거가 [2]로 LLM에 가고 인용할 수 있다
# 시험 조각에는 위치 값이 없어 문서 안 순서를 seq로 준다. 서식(f1)은 다른 문서로 둬서 넓힌 뒤 순서가 h1, h2, f1이 되게 한다
doc_hits = [{"chunk": HITS[0]["chunk"] | {"seq": 1}, "score": 0.7}, {"chunk": HITS[1]["chunk"] | {"doc_id": "YGPA-Y"}, "score": 0.6}]
extra = html_text | {"chunk_id": "h2", "text": "추가 안내 문단입니다.", "seq": 2}
with patch.dict(os.environ, {"RAG_READ": "doc"}), patch.object(search, "doc_chunks", lambda docs, q="": {html_text["doc_id"]: [HITS[0]["chunk"], extra]}):
    ev = run("선박제원 신고는?", ["추가 안내입니다[2].\n", '@@META {"type": "answer", "options": [], "actions": [], "forms": []}'], hits=doc_hits)
assert "[2] 문서 · 신청자격 · 신청절차\n추가 안내 문단입니다." in calls["chat"][-1][-1]["content"]
assert [s["chunk_id"] for s in ev[-2][1]] == ["h1", "h2", "f1"]
with SessionLocal() as db:
    assert "read_s" in db.scalars(select(ChatLog).order_by(ChatLog.id.desc())).first().timings
# 문서를 읽다 DB 오류가 나도 고른 근거만으로 답한다
def broken(docs, q=""):
    raise RuntimeError("DB 끊김")
with patch.dict(os.environ, {"RAG_READ": "doc"}), patch.object(search, "doc_chunks", broken):
    ev = run("선박제원 신고는?", ["신고합니다[1].\n", '@@META {"type": "answer", "options": [], "actions": [], "forms": []}'])
assert ev[-1][0] == "done" and [s["chunk_id"] for s in ev[-2][1]] == ["h1", "f1"]


def direct(question, llm_pieces, hits=HITS):
    """/chat 대신 rag_real.answer를 직접 불러 (본문, Answer)를 돌려준다. trace는 화면·로그에 나가지 않아 이렇게 본다"""
    async def fake_embed(text):
        return [0.1] * 1024

    async def fake_chat(messages, max_tokens, temperature, model=gpu.LLM_MODEL):
        if model != gpu.LLM_MODEL:
            yield "있음"
            return
        calls["chat"].append(messages)
        for p in llm_pieces:
            yield p

    async def go():
        result = rag_real.answer([Message(role="user", content=question)])
        return "".join([p async for p in result.tokens]), result

    with patch.object(gpu, "embed", fake_embed), patch.object(gpu, "chat_stream", fake_chat), \
            patch.object(search, "search", lambda v, k, q="", max_law=None: hits):
        return asyncio.run(go())


PLAIN = ["신고합니다[1].\n", '@@META {"type": "answer", "options": [], "actions": [], "forms": []}']
# 24. 읽기 기록: 더한 조각 수(read_added)는 늘 남고, 넓히기가 실패하면 그 오류 이름(read_error)도 남는다
_, r = direct("선박제원 신고는?", PLAIN)
assert r.trace["read_added"] == 0 and "read_error" not in r.trace, r.trace  # 끄면 0
with patch.dict(os.environ, {"RAG_READ": "doc"}), patch.object(search, "doc_chunks", lambda docs, q="": {html_text["doc_id"]: [HITS[0]["chunk"], extra]}):
    _, r = direct("선박제원 신고는?", PLAIN, hits=doc_hits)
assert r.trace["read_added"] == 1 and r.trace["read_chunks"] == ["h1", "h2", "f1"] and "read_error" not in r.trace, r.trace
with patch.dict(os.environ, {"RAG_READ": "doc"}), patch.object(search, "doc_chunks", broken):
    _, r = direct("선박제원 신고는?", PLAIN)
assert r.trace["read_error"] == "RuntimeError" and r.trace["read_added"] == 0, r.trace

# 25. 구절 기록은 정리 줄이 깨져도 같은 칸을 갖는다 (없는 값은 0)
QUOTE_KEYS = {"kept", "dropped_unverified", "dropped_uncited", "dropped_sentences", "stripped_citations", "kept_openers", "total", "verified", "moved",
              "format_fail", "blocked"}
with patch.dict(os.environ, {"RAG_QUOTE": "on"}):
    _, broken_meta = direct("선박제원 신고는?", ["Port-MIS로 신고합니다[1].\n", '@@META {"type": "answ'])
    _, good = direct("선박제원 신고는?", ["Port-MIS로 신고합니다[1].\n", META % ("[]", json.dumps({"1": Q1}, ensure_ascii=False))])
assert set(broken_meta.trace["quotes"]) == QUOTE_KEYS and broken_meta.trace["quotes"]["format_fail"], broken_meta.trace
assert all(broken_meta.trace["quotes"][k] == 0 for k in QUOTE_KEYS - {"format_fail", "blocked"}), broken_meta.trace
assert set(good.trace["quotes"]) == QUOTE_KEYS and good.trace["quotes"]["verified"] == 1, good.trace

# 26. 읽기 + 구절을 함께: 더한 조각(h2)을 인용하고 구절도 그 조각에서 확인되면, 출처·번호가 그 조각을 가리킨다
with patch.dict(os.environ, {"RAG_READ": "doc", "RAG_QUOTE": "on"}), \
        patch.object(search, "doc_chunks", lambda docs, q="": {html_text["doc_id"]: [HITS[0]["chunk"], extra]}):
    ev = run("선박제원 신고는?", ["추가 안내입니다[2].\n", META % ("[]", json.dumps({"2": "추가 안내 문단입니다"}, ensure_ascii=False))], hits=doc_hits)
    text, r = direct("선박제원 신고는?", ["추가 안내입니다[2].\n", META % ("[]", json.dumps({"2": "추가 안내 문단입니다"}, ensure_ascii=False))], hits=doc_hits)
assert text_of(ev) == "추가 안내입니다[1]." and [s["chunk_id"] for s in ev[-2][1]] == ["h2"], (text_of(ev), ev[-2][1])
assert r.trace["read_added"] == 1 and r.trace["quotes"]["verified"] == 1 and not r.trace["quotes"]["blocked"], r.trace

# 27. 판정 통과 + 구절: 판정이 있음이면 구절 대조를 거친 답이 한 번에 나간다
with patch.dict(os.environ, {"RAG_GATE": "on", "RAG_QUOTE": "on"}), patch.object(gate, "answerable", judge(True, 0.01)):
    ev = run("선박제원 신고는?", ["Port-MIS로 신고합니다[1].\n\n1. 신고서 작성[2]\n", META % ("[]", json.dumps({"1": Q1}, ensure_ascii=False))])
assert text_of(ev) == "Port-MIS로 신고합니다[1]." and [s["chunk_id"] for s in ev[-2][1]] == ["h1"], text_of(ev)
assert len([1 for e, _ in ev if e == "token"]) == 1 and ev[-1][1]["answer_type"] == "answer"

# 28. Port-MIS 안내의 근거 번호도 다시 매긴 번호로: 서식이 [2]였다가 [1]이 되면 안내도 [1]
pm_form = form | {"chunk_id": "pm1", "text": "[별지 제1호서식] 내항선 출입 신고서\n온라인 신청: 항만운영정보시스템(Port-MIS)에서도 신청할 수 있습니다."}
pm_hits = [{"chunk": html_text | {"chunk_id": "h0"}, "score": 0.7}, {"chunk": pm_form, "score": 0.6}]
with patch.dict(os.environ, {"RAG_QUOTE": "on"}):
    ev = run("출입 신고서 어디서 받아요?", ["신고서를 작성합니다[2].\n", META % ("[]", json.dumps({"2": "내항선 출입 신고서"}, ensure_ascii=False))], hits=pm_hits)
assert text_of(ev) == "신고서를 작성합니다[1]." + rag_real.PORT_MIS_NOTE.format(n=1), text_of(ev)
assert [s["chunk_id"] for s in ev[-2][1]] == ["pm1"]

print("OK")
