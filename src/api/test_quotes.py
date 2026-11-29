"""인용 구절 대조 확인 (GPU·DB 없이): uv run python test_quotes.py"""
import hashlib
import os
import tempfile
from unittest.mock import patch

tmp = tempfile.mkdtemp()
os.environ["DATABASE_URL"] = f"sqlite:///{tmp}/test.db"
os.environ["CHROMA_PATH"] = f"{tmp}/chroma"

from app import prompt, quotes  # noqa: E402
from app.prompt import Meta  # noqa: E402
from app.schemas import Message  # noqa: E402

T = "회원증은 신분증을 가지고  안내데스크에서 발급받습니다.\n사용료는 1,000원입니다."
R = [{"chunk": {"text": T}}, {"chunk": {"text": "가입 신청서를 작성합니다."}}]

# 1. 띄어쓰기 차이는 무시, 숫자가 다르면 거짓, …로 줄이면 조각마다
assert quotes.quote_in("신분증을 가지고 안내데스크에서", T)
assert not quotes.quote_in("사용료는 1,500원입니다", T)
assert quotes.quote_in("신분증을 가지고 … 발급받습니다", T)
assert not quotes.quote_in("신분증을 가지고 … 반납합니다", T)

# 2. 번호별 확인: 하나만 맞아도 통과, 너무 짧은 구절·다른 근거의 구절·없는 번호는 탈락
assert quotes.verified({1: ["없는 구절입니다 정말로", "신분증을 가지고 안내데스크에서"]}, R, 3000) == {1}
assert quotes.verified({1: ["입니다"]}, R, 3000) == set()
assert quotes.verified({2: ["신분증을 가지고 안내데스크에서"], 9: ["가입 신청서를 작성합니다"]}, R, 3000) == set()

# 3. 줄 거르기: 확인된 번호가 없는 줄과 번호 없는 줄을 빼고 목록 번호를 다시 매긴다
body = "요약입니다[1][2].\n\n1. 첫 단계[2]\n2. 둘째 단계[3]\n3. 셋째 단계[1]\n안내 문장입니다."
out, stats = quotes.filter_lines(body, {1})
assert out == "요약입니다[1].\n\n1. 셋째 단계[1]", out
assert stats == {"kept": 2, "dropped_unverified": 2, "dropped_uncited": 1, "dropped_sentences": 0, "stripped_citations": 1}, stats

# 3-1. 줄 머리의 날짜("2026. 3. 1.", "12. 31.")는 목록 번호가 아니다. 진짜 목록은 빠진 항목 뒤로 번호를 당긴다
for line in ("2026. 3. 1.부터 신고합니다[1].", "12. 31.까지 접수합니다[1]."):
    assert quotes.filter_lines(line, {1})[0] == line, line
    assert quotes.filter_lines(f"요약입니다[1].\n\n1. 첫 단계[1]\n{line}", {1})[0].endswith("\n" + line)
assert quotes.filter_lines("1. 가[1]\n2. 나[2]\n3. 다[1]", {1})[0] == "1. 가[1]\n2. 다[1]"
assert quotes.filter_lines("1. 가[2]\n2. 나[1]\n3. 다[1]", {1})[0] == "1. 나[1]\n2. 다[1]"  # 1번이 빠져도 1부터

# 3-2. 한 줄 안에서 확인 안 된 근거 번호만 달린 문장은 뺀다 (DROP_SENTENCES). 확인된 번호가 함께 달린 문장은 남기고 번호만 지운다
out, stats = quotes.filter_lines("사용료는 1,000원입니다[1]. 감면은 50%까지 됩니다[2].", {1})
assert out == "사용료는 1,000원입니다[1].", out
assert (stats["kept"], stats["dropped_sentences"], stats["stripped_citations"]) == (1, 1, 0), stats
out, stats = quotes.filter_lines("감면은 50%까지 됩니다[2]. 사용료는 1,000원입니다[1].", {1})
assert out == "사용료는 1,000원입니다[1].", out  # 앞 문장이 빠져도 앞에 빈칸이 남지 않는다
out, stats = quotes.filter_lines("1. 감면은 50%까지 됩니다[2]. 사용료는 1,000원입니다[1].", {1})
assert out == "1. 사용료는 1,000원입니다[1].", out  # 목록 머리는 남는다
out, stats = quotes.filter_lines("사용료는 1,000원이고 감면됩니다 [1][2]. 안내 문장입니다", {1})
assert out == "사용료는 1,000원이고 감면됩니다 [1]. 안내 문장입니다", out  # 번호 없는 문장은 그대로
assert (stats["dropped_sentences"], stats["stripped_citations"]) == (0, 1), stats
assert quotes.filter_lines("문장 [2]. 둘째[1]", {1})[0] == "둘째[1]"
assert quotes.filter_lines("가[1]와 나 [2]", {1})[0] == "가[1]와 나"  # 문장 끝이 아닌 번호 뒤에서는 나누지 않는다, 빈칸 없이 지움
assert quotes.filter_lines("문장 [1][2].", {1})[0] == "문장 [1]."
# 문장 가운데 달린 번호(뒤에 마침표가 없다)에서는 나누지 않는다: 문장이 중간에 잘려 나가면 안 된다
out, stats = quotes.filter_lines("신분증[1] 및 신청서[2]를 제출합니다.", {1})
assert out == "신분증[1] 및 신청서를 제출합니다.", out
assert (stats["dropped_sentences"], stats["stripped_citations"]) == (0, 1), stats
assert quotes.filter_lines("Port-MIS[1] 또는 방문[2]으로 신청합니다.", {1})[0] == "Port-MIS[1] 또는 방문으로 신청합니다."
assert quotes.filter_lines("신청합니다.[1] 감면됩니다.[2]", {1})[0] == "신청합니다.[1]"  # 마침표가 번호 앞에 와도 문장 끝이다
# 목록 항목이 소수("3.5톤")로 시작해도 목록이다 (날짜가 아니다)
assert quotes.filter_lines("1. 가[1]\n2. 3.5톤 이하[2]\n3. 다[1]", {1})[0] == "1. 가[1]\n2. 다[1]"
assert quotes.filter_lines("1. 가[2]\n2. 3.5톤 이하[1]", {1})[0] == "1. 3.5톤 이하[1]"
with patch.object(quotes, "DROP_SENTENCES", False):  # 끄면 예전처럼 줄 단위만 (번호만 지운다)
    out, stats = quotes.filter_lines("사용료는 1,000원입니다[1]. 감면은 50%까지 됩니다[2].", {1})
    assert out == "사용료는 1,000원입니다[1]. 감면은 50%까지 됩니다.", out
    assert (stats["dropped_sentences"], stats["stripped_citations"]) == (0, 1), stats
c = quotes.check("가입합니다[1]. 지어낸 말[2].", Meta(quotes={1: ["신분증을 가지고 안내데스크에서"]}, parsed=True), R, 3000)
assert c.text == "가입합니다[1]." and c.stats["dropped_sentences"] == 1 and "stripped_citations" in c.stats, c

# 4. 번호 다시 매기기
assert quotes.renumber("가[3].\n\n1. 나[1][3]") == ("가[1].\n\n1. 나[2][1]", {3: 1, 1: 2})

# 5. check: 정리 줄을 못 읽었으면 그대로 통과(format_fail), 다 빠지면 empty
ok = quotes.check("회원증 발급[1].", Meta(quotes={1: ["신분증을 가지고 안내데스크에서"]}, parsed=True), R, 3000)
assert (ok.text, ok.format_fail, ok.empty) == ("회원증 발급[1].", False, False)
broken = quotes.check("회원증 발급[1].", Meta(), R, 3000)
assert (broken.text, broken.format_fail, broken.empty) == ("회원증 발급[1].", True, False)
none = quotes.check("회원증 발급[1].", Meta(parsed=True), R, 3000)
assert none.empty and not none.format_fail and none.stats["dropped_unverified"] == 1

# 6. 정리 줄의 quotes 읽기: 값이 글이든 목록이든, 키가 글이든 수든
m = prompt.parse_meta('@@META {"type": "answer", "options": [], "actions": [], "forms": [], "quotes": {"1": "가나다", "2": ["라마", 3]}}')
assert m.parsed and m.quotes == {1: ["가나다"], 2: ["라마"]}, m
assert not prompt.parse_meta("@@META {깨짐").parsed
# 키를 "[1]"처럼 대괄호째 적어도 1번으로 읽는다
m = prompt.parse_meta('@@META {"type": "answer", "quotes": {"[1]": "가나다", " [2] ": "라마", "[x]": "바사"}}')
assert m.quotes == {1: ["가나다"], 2: ["라마"]}, m

# 7. 끄면 지시문이 변경 전과 글자까지 같다 (값은 변경 전에 적어 둔 것)
SYSTEM_SHA = "72d1528907bda93144e935c0ee2f41a4a3f4c471804bed036dc38e7e4c0501e8"
REMINDER_SHA = "d4761a4c1cc71170d347ea6512ca4a38a74ba8f890c98c7a7cb85731d67a9ecc"
assert hashlib.sha256(prompt.system_prompt().encode()).hexdigest() == SYSTEM_SHA
assert hashlib.sha256(prompt.REMINDER.encode()).hexdigest() == REMINDER_SHA
assert "quotes" not in prompt.system_prompt() and prompt.QUOTE_EXAMPLE in prompt.system_prompt(True)

# 8. 지시문 예시의 구절은 코드의 대조 기준(MIN_QUOTE)을 넘는다. 켜면 질문 옆 요약에도 구절 안내가 붙는다
example = prompt.parse_meta(prompt.QUOTE_EXAMPLE)
assert example.quotes and all(len(quotes._nq(q)) >= max(quotes.MIN_QUOTE, 10) for v in example.quotes.values() for q in v), example
assert prompt.REMINDER.endswith(")")  # 켤 때 REMINDER[:-1] + QUOTE_REMINDER + ")"로 붙인다
msgs = [Message(role="user", content="회원증은 어떻게 받나요?")]
hits = [{"chunk": {"title": "가짜 안내", "text": T, "source_locator": {"kind": "processed_text"}}}]
assert prompt.QUOTE_REMINDER in prompt.build_messages(msgs, hits, quote=True)[-1]["content"]
assert prompt.QUOTE_REMINDER not in prompt.build_messages(msgs, hits)[-1]["content"]
print("ok")
