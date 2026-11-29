"""인용 구절 대조 확인 (GPU·DB 없이): uv run python test_quotes.py"""
import hashlib
import os
import tempfile

tmp = tempfile.mkdtemp()
os.environ["DATABASE_URL"] = f"sqlite:///{tmp}/test.db"
os.environ["CHROMA_PATH"] = f"{tmp}/chroma"

from app import prompt, quotes  # noqa: E402
from app.prompt import Meta  # noqa: E402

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
assert stats == {"kept": 2, "dropped_unverified": 2, "dropped_uncited": 1}, stats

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

# 7. 끄면 지시문이 변경 전과 글자까지 같다 (값은 변경 전에 적어 둔 것)
SYSTEM_SHA = "72d1528907bda93144e935c0ee2f41a4a3f4c471804bed036dc38e7e4c0501e8"
REMINDER_SHA = "d4761a4c1cc71170d347ea6512ca4a38a74ba8f890c98c7a7cb85731d67a9ecc"
assert hashlib.sha256(prompt.system_prompt().encode()).hexdigest() == SYSTEM_SHA
assert hashlib.sha256(prompt.REMINDER.encode()).hexdigest() == REMINDER_SHA
assert "quotes" not in prompt.system_prompt() and "quotes" in prompt.system_prompt(quote=True)
print("ok")
