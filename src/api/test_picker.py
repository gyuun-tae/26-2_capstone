"""줄 고르기(app/picker.py) 시험 — GPU 없이. 실행: uv run python test_picker.py"""
import asyncio
import os

from app import gpu, picker
from app.schemas import Message

T1 = "제10조(신고)\n① 위험물을 들여오려는 자는 신고서를 낸다.\n다만 화물창이 둘 이상인 탱커만\n화물적부도를 낸다.\n② 관리청은 확인한다.\n③ 그 밖의 사항"
T2 = "이용 안내\n※ 경보 해제 시까지 예약이 제한됨\n본관: 평일 9~18시\n분관: 평일 9~20시"
hits = [{"chunk": {"title": "가짜 규칙", "text": T1, "source_locator": {"kind": "processed_text"}}, "score": 0.7},
        {"chunk": {"title": "가짜 안내", "text": T2, "source_locator": {"kind": "processed_text"}}, "score": 0.6}]
LIMIT = 3000
counts = [len(picker.lines_of(h["chunk"], LIMIT)) for h in hits]
assert counts == [6, 4]

# 읽기: 범위(~, -), 줄 머리째 옮긴 것, 목록, 없는 번호
assert picker.parse('{"1": "2~3, 5", "2": "3"}', counts) == {1: {2, 3, 5}, 2: {3}}
assert picker.parse('고른 줄: {"1": "2-4"}', counts) == {1: {2, 3, 4}}
assert picker.parse('{"1": "1-2~1-3", "2": "2-3, 2-4"}', counts) == {1: {2, 3}, 2: {3, 4}}
assert picker.parse('{"[2]": [3, "4"], "7": "1", "1": "99"}', counts) == {2: {3, 4}}
assert picker.parse("{}", counts) == {} and picker.parse("모르겠음", counts) is None and picker.parse("[1, 2]", counts) is None

# 줄이기: 앞뒤 한 줄, 첫 줄, 건너뛴 자리 표시, 공지 줄은 고르지 않아도, 고르지 않은 근거는 제목만
narrowed = picker.narrow(hits, {1: {4}}, LIMIT)
assert narrowed[0]["chunk"]["text"] == "제10조(신고)\n(…)\n다만 화물창이 둘 이상인 탱커만\n화물적부도를 낸다.\n② 관리청은 확인한다."
assert narrowed[1]["chunk"]["text"] == "※ 경보 해제 시까지 예약이 제한됨" and hits[0]["chunk"]["text"] == T1  # 원본은 그대로
assert picker.narrow(hits, {2: {4}}, LIMIT, pad=0)[0]["chunk"]["text"] == "(이 근거에서는 고른 줄 없음)"
assert picker.narrow(hits, {2: {4}}, LIMIT, pad=0)[1]["chunk"]["text"] == "이용 안내\n※ 경보 해제 시까지 예약이 제한됨\n(…)\n분관: 평일 9~20시"

# 요청 글: 줄마다 "근거-줄|"
asked = picker.build([Message(role="user", content="화물적부도는 누가 내나요?")], hits, False, LIMIT)[-1]["content"]
assert "1-4| 화물적부도를 낸다." in asked and "2-3| 본관: 평일 9~18시" in asked and asked.rstrip().endswith("고른 줄(JSON):")

# 고르기: 정상 / 빈 목록 / 형식 실패 / 호출 실패 → 뒤 셋은 근거 그대로
replies = iter(['{"1": "3~4"}', "{}", "글쎄요", RuntimeError("끊김")])


async def fake(messages, max_tokens, temperature, model=None):
    reply = next(replies)
    if isinstance(reply, Exception):
        raise reply
    yield reply

gpu.chat_stream, real = fake, gpu.chat_stream
try:
    msgs = [Message(role="user", content="화물적부도는 누가 내나요?")]
    got, info = asyncio.run(picker.pick(msgs, hits, False, LIMIT))
    assert "화물적부도" in got[0]["chunk"]["text"] and "③" not in got[0]["chunk"]["text"] and info["picked"] == 2 and info["lines"] == 10 and info["sources"] == [1]
    for want in ({"empty": True, "lines": 10}, {"fail": "format"}, {"fail": "RuntimeError"}):
        got, info = asyncio.run(picker.pick(msgs, hits, False, LIMIT))
        assert got is hits and info == want, info
finally:
    gpu.chat_stream = real
assert not picker.enabled()
os.environ["RAG_SELECT"] = "on"
assert picker.enabled()
del os.environ["RAG_SELECT"]
print("ok")

# 잘린 출력 (MAX_TOKENS): 읽히는 쌍은 살리고 잘린 마지막 항목은 버린다
assert picker.parse('{"1": "3~5", "2": "7, 8, 1', [10, 10]) == {1: {3, 4, 5}, 2: {7, 8}}, picker.parse('{"1": "3~5", "2": "7, 8, 1', [10, 10])
assert picker.parse('{"1": "3~5", "2": "7', [10, 10]) == {1: {3, 4, 5}}
assert picker.parse("모르겠습니다", [10, 10]) is None
print("ok (잘린 출력)")
