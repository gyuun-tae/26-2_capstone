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
LOC = {"kind": "processed_text"}
R = [{"chunk": {"title": "도서관 회원증 발급 안내", "text": T, "source_locator": LOC}},
     {"chunk": {"title": "가입 안내", "text": "가입 신청서를 작성합니다.", "source_locator": LOC}}]

# 1. 띄어쓰기 차이는 무시, 숫자가 다르면 거짓, …로 줄이면 조각마다
assert quotes.quote_in("신분증을 가지고 안내데스크에서", T)
assert not quotes.quote_in("사용료는 1,500원입니다", T)
assert quotes.quote_in("신분증을 가지고 … 발급받습니다", T)
assert not quotes.quote_in("신분증을 가지고 … 반납합니다", T)

# 1-1. 거의 그대로인 구절 (quote_near): 끝 어미, 가운데 조사 하나, 한 구절 안에서 건너뛴 것만 인정한다
assert quotes.quote_near("회원증은 신분증을 가지고 안내데스크에서 발급받는다", T)  # 끝 어미
LAW = ("제10조(제출) 내항선의 선장은 별지 제1호서식에 따른 내항선 출입신고서를 지방해양수산청장에게 제출하여야 한다. "
       "신청일부터 100일 이내에 제출하여야 합니다.")
assert quotes.quote_near("내항선의 선장은 별지 제1호서식에 따른 내항선 출입신고서를 제출하여야 한다", LAW)  # 가운데 건너뜀
assert quotes.quote_near("위험물 하역은 자체안전관리계획의 승인을 받아야 한다", "위험물의 하역은 자체안전관리계획의 승인을 받아야 합니다.")  # 조사 + 어미
assert quotes.quote_near("외국인은 회원증을 발급받을 수 없다", "외국인은 회원증을 발급받을 수 없습니다.")  # 부정 표현이 원문 그대로면 인정
# 조문 번호와 괄호 글을 빼고 옮긴 구절, 「(이하 "X"라 한다)」로 정의한 이름으로 옮긴 구절, 준말("해야")로 쓴 구절
RULE = ('② 「항만운송사업법」 제4조에 따라 항만하역사업을 관리청에 등록한 자(이하 "항만하역사업자"라 한다)는 법 제9조제1항 전단에 따라 '
        "자체안전관리계획을 수립하여 항만하역사업을 시작하기 전까지 관리청의 승인을 받아야 한다.\n"
        "③ 항만운송 참여자는 법 제8조제1항에 따라 항만운송 종사자(국내에서만 일하는 사람을 말한다)에게 안전교육을 실시해야 한다.")
assert quotes.quote_near("항만하역사업자는 자체안전관리계획을 수립하여 관리청의 승인을 받아야 한다", RULE)
assert quotes.quote_near("항만운송 참여자는 항만운송 종사자에게 안전교육을 실시하여야 한다", RULE)
assert not quotes.quote_near("항만하역사업자는 항만운송 종사자에게 안전교육을 실시해야 한다", RULE)  # 줄을 넘어 이어 붙였다
# 금지문을 긍정문으로 옮긴 구절 (어미만 다른 것처럼 보인다), 문장이 더 이어지는데 끊은 구절
assert not quotes.quote_near("누구든지 항만시설을 무단으로 사용한다", "누구든지 항만시설을 무단으로 사용하여서는 안 된다.")
assert not quotes.quote_near("위험물과 일반화물을 동시에 하역한다", "위험물과 일반화물을 동시에 하역하지 말 것")
assert not quotes.quote_near("국제유람선의 선박입출항료는 면제된다", "국제유람선의 선박입출항료는 면제되는 대상에는 해당하지 않는다.")
# 조사처럼 보이는 "만"·"도", 짝이 다른 조사 바꿈, 숫자 바로 뒤의 조사
assert not quotes.quote_near("위반한 자에게는 200원 이하의 과태료를 부과한다", "위반한 자에게는 200만원 이하의 과태료를 부과한다.")
assert not quotes.quote_near("회원만 체육시설을 이용할 수 있습니다", "회원은 체육시설을 이용할 수 있습니다.")
assert not quotes.quote_near("항만하역사업자가 관리청을 감독하여야 한다", "항만하역사업자를 관리청이 감독하여야 한다.")
assert quotes.quote_near("항만하역사업자을 관리청이 감독하여야 한다", "항만하역사업자를 관리청이 감독하여야 한다.")  # 같은 짝(을/를)
# 한 문장 안에서 절을 바꿔 이은 구절, 조건을 뺀 구절, 낱말 가운데를 건너뛴 구절, 숫자·부정이 든 괄호 글을 건너뛴 구절
assert not quotes.quote_near("보호수역의 범위는 해양수산부령으로 정한다",
                             "보호수역의 범위는 대통령령으로 정하고, 그 밖에 필요한 사항은 해양수산부령으로 정한다.")
assert not quotes.quote_near("사용료는 관리청이 인정하는 감면할 수 있다", "사용료는 관리청이 인정하는 경우에만 감면할 수 있다.")
assert not quotes.quote_near("관리청은 항만시설 사용허가를 하여야 한다", "관리청은 항만시설 사용허가를 취소하여야 한다.")
assert not quotes.quote_near("사업 개시일 이전에 관리청에 신고하여야 한다", "사업 개시일(30일 전까지를 말한다) 이전에 관리청에 신고하여야 한다.")
# 표의 다른 칸에 있는 값을 이어 붙인 구절, 조건("…한 때에 한해", "…하는 경우")을 뺀 구절
ROW = "| 여수항 낙포부두 주차장 | 무료개방 | 광양항 중마부두 주차장 | 유료개방 |"
assert not quotes.quote_near("여수항 낙포부두 주차장 유료개방", ROW)
assert quotes.quote_near("여수항 낙포부두 주차장 무료개방", ROW) and quotes.quote_exact("여수항 낙포부두 주차장 무료개방", ROW)  # 바로 옆 칸
assert not quotes.quote_near("보호자는 시설을 이용할 수 있습니다", "보호자는 미취학 아동을 동반한 때에 한해 시설을 이용할 수 있습니다.")
assert not quotes.quote_near("관리청은 사용료를 감면할 수 있다", "관리청은 공익 목적으로 사용하는 경우 사용료를 감면할 수 있다.")
assert not quotes.quote_near("보호자는 시설을 이용할 수 있습니다", "보호자는 미취학 아동을 동반할 때 시설을 이용할 수 있습니다.")
assert not quotes.quote_near("방문객은 출입증을 발급받을 수 있습니다", "방문객은 신분증을 지참하시면 출입증을 발급받을 수 있습니다.")
assert not quotes.quote_near("홍보관 견학은 예약할 수 있습니다", "홍보관 견학은 단체로만 예약할 수 있습니다.")
# 쉼표·빗금·가운뎃점·탭으로 나란히 놓인 말을 이어 붙인 구절 ("하고" 없이 나열한 문장)
assert not quotes.quote_near("여수항 낙포부두 주차장은 유료로 운영합니다", "여수항 낙포부두 주차장은 무료, 광양항 중마부두 주차장은 유료로 운영합니다.")
for sep in (" / ", " · ", "\t", " ║ "):
    assert not quotes.quote_near("여수항 낙포부두 주차장 유료개방", f"여수항 낙포부두 주차장{sep}무료개방{sep}광양항 중마부두 주차장{sep}유료개방"), sep
# 쉼표·빗금을 넘어 그대로 옮긴 구절은 인정한다 (어미만 다르다)
assert quotes.quote_near("신분증, 신청서, 사업계획서, 등기부등본, 인감증명서, 통장 사본을 제출한다",
                         "신분증, 신청서, 사업계획서, 등기부등본, 인감증명서, 통장 사본을 제출하여야 합니다.")
assert quotes.quote_near("입주기업은 ㎡당 177원/월을 납부한다", "입주기업은 ㎡당 177원/월을 납부하여야 한다.")
assert quotes.quote_near("사용료는 1,000원을 납부한다", "사용료는 1,000원을 납부하여야 합니다.")  # 수 안의 쉼표는 경계가 아니다
# 부정 표현이 줄이나 표 칸이 바뀐 뒤에 오는 문장을 긍정문으로 옮긴 구절
assert not quotes.quote_near("다목에 따른 감경과 중복하여 적용한다", "다만, 다목에 따른 감경과 중복하여 적용하지\n않는다.")
assert not quotes.quote_near("누구든지 항만시설을 무단으로 사용한다", "누구든지 항만시설을 무단으로 사용하여서는\n안 된다.")
assert not quotes.quote_near("위험물과 일반화물을 동시에 하역한다", "위험물과 일반화물을 동시에 하역하지\n말 것")
assert not quotes.quote_near("대형 화물차의 야간 주차를 허용한다", "| 대형 화물차의 야간 주차를 허용하지 | 아니함 |")
assert quotes.quote_near("② 30일 이내에 관리청에 신고서를 제출한다", "② 30일 이내에 관리청에 신고서를 제출하여야 한다.")  # "②"는 숫자가 아니다

# 1-2. 글자 그대로 (quote_exact): 숫자 가운데서 끊긴 자리는 치지 않고, "…"로 줄인 구절은 조각이 순서대로 있으며 사이에 부정·숫자가 없어야 한다
assert quotes.quote_exact("신분증을 가지고 … 발급받습니다", T) and quotes.quote_exact("사용료는 1,000원입니다", T)
assert not quotes.quote_exact("신청일부터 10", "신청일부터 100일 이내에 제출합니다.")
assert not quotes.quote_exact("000원을 납부하여야 합니다", "사용료 10,000원을 납부하여야 합니다.")
assert not quotes.quote_exact("소형차의 1일 주차요금은 … 10,000원입니다",
                              "소형차의 1일 주차요금은 5,000원입니다. 대형차의 1일 주차요금은 10,000원입니다.")
assert not quotes.quote_exact("외국인은 회원증을 … 발급받을 수 있습니다", "외국인은 회원증을 발급받을 수 없습니다. 다만 내국인은 발급받을 수 있습니다.")
assert not quotes.quote_exact("발급받습니다 … 신분증을 가지고", T)  # 순서가 뒤집혔다
ITEMS = "다음 각 호의 서류를 제출하여야 한다.\n1. 사업계획서\n2. 법인 등기사항증명서\n3. 납세증명서"
assert quotes.quote_exact("다음 각 호의 서류를 제출하여야 한다 … 3. 납세증명서", ITEMS)  # 호 머리("1.", "2.")는 숫자로 치지 않는다
assert quotes.quote_exact("지방해양수산청장에게 제출", '지방해양수산청장(이하 "관리청"이라 한다)에게 제출')  # 짧은 괄호 글은 지우고 본다
assert not quotes.quote_exact("사업 개시일 이전에 신고", "사업 개시일(30일 전까지를 말한다) 이전에 신고")  # 숫자가 든 괄호 글은 지우지 않는다
# 숫자가 다른 구절: 근거의 다른 곳에 같은 숫자가 있어도("제10조") 탈락
assert not quotes.quote_near("사용료는 1,500원입니다", T)
assert not quotes.quote_near("신청일부터 10일 이내에 제출하여야 합니다", LAW)
assert not quotes.quote_near("대형차 사용료는 1,000원을 납부하여야 합니다", "소형차 사용료는 1,000원이다. 대형차 사용료는 10,000원을 납부하여야 합니다.")
assert not quotes.quote_near("사용료의 100분의 5를 감면할 수 있다고 정한다", "제5조 사용료의 100분의 50를 감면할 수 있다고 정한다")
assert not quotes.quote_near("2025년 12월 31일까지 감면을 적용합니다", "2025년 고시. 2026년 12월 31일까지 감면을 적용합니다")
# 뜻이 뒤집힌 구절: 부정 표현을 넣거나 뺀 것, 반대말로 바꾼 것
assert not quotes.quote_near("외국인은 회원증을 발급받을 수 있습니다", "외국인은 회원증을 발급받을 수 없습니다. 다만 내국인은 발급받을 수 있습니다.")
assert not quotes.quote_near("미성년자는 시설 이용이 가능합니다", "미성년자는 시설 이용이 불가능합니다.")
assert not quotes.quote_near("선장은 출입 신고를 하여야 한다", "선장은 출입 신고를 하지 아니하여도 된다. 다만 위험물 운반선은 신고를 하여야 한다.")
assert not quotes.quote_near("총톤수 500톤 이하의 선박은 신고를 면제한다", "총톤수 500톤 이상의 선박은 신고를 면제한다")
assert not quotes.quote_near("입항 24시간 이후에 신고하여야 한다", "입항 24시간 이전에 신고하여야 한다")
assert not quotes.quote_near("주간에는 테니스장을 유료로 개방하고 있습니다", "주간에는 테니스장을 무료로 개방하고 있습니다")
assert not quotes.quote_near("선장은 출입신고서를 관리청에 제출할 수 있다", "선장은 출입신고서를 관리청에 제출하여야 한다.")
assert not quotes.quote_near("외국인도 회원증을 발급받지 못하는 것은 아닙니다", "외국인도 회원증을 발급받습니다. 안내데스크에서 접수합니다.")
# 다른 문장·표 행의 말을 이어 붙인 구절, 앞뒤에 말을 지어 붙인 구절
PARKING = "소형차의 1일 주차요금은 5,000원입니다. 대형차의 1일 주차요금은 10,000원입니다."
TABLE = "- 행 2, 열 1 [구분]: 소형차\n- 행 2, 열 2 [요금]: 1일 주차요금 5,000원\n- 행 3, 열 1 [구분]: 대형차\n- 행 3, 열 2 [요금]: 1일 주차요금 10,000원"
ARTICLES = "제3조(신고) 내항선의 선장은 입항 전에 신고하여야 한다.\n제4조(허가) 외항선의 선장은 관리청의 허가를 받아야 한다."
assert not quotes.quote_near("소형차의 1일 주차요금은 10,000원입니다", PARKING)
assert not quotes.quote_near("소형차 1일 주차요금 10,000원입니다", TABLE)
assert not quotes.quote_near("내항선의 선장은 관리청의 허가를 받아야 한다", ARTICLES)
assert not quotes.quote_near("신분증을 지참하고 방문하면 안내데스크에서 발급받습니다", T)
assert not quotes.quote_near("주말에도 민원실에서 출입증을 발급받을 수 있습니다", "평일에는 민원실에서 출입증을 발급받을 수 있습니다")
assert not quotes.quote_near("신청서는 항만운영팀에 제출하며 수수료는 무료", "신청서는 항만운영팀에 제출하며 접수 후 처리됩니다")
assert quotes.quote_in("기상악화로 인한 통제선박", "┃기상악화로┃┃││인한 통제선박 및")  # 표 테두리 글자는 무시
with patch.object(quotes, "NEAR", False):  # 끄면 글자 그대로만
    assert not quotes.quote_near("회원증은 신분증을 가지고 안내데스크에서 발급받는다", T)
    assert quotes.verified({1: ["회원증은 신분증을 가지고 안내데스크에서 발급받는다"]}, R, 3000) == set()
assert quotes.verified({1: ["회원증은 신분증을 가지고 안내데스크에서 발급받는다"]}, R, 3000) == {1}

# 2. 번호별 확인: 하나만 맞아도 통과, 너무 짧은 구절·다른 근거의 구절·없는 번호는 탈락
assert quotes.verified({1: ["없는 구절입니다 정말로", "신분증을 가지고 안내데스크에서"]}, R, 3000) == {1}
assert quotes.verified({1: ["입니다"]}, R, 3000) == set()
assert quotes.verified({2: ["신분증을 가지고 안내데스크에서"], 9: ["가입 신청서를 작성합니다"]}, R, 3000) == set()
# 머리줄(제목)만 옮긴 구절은 주장을 뒷받침하지 않는다. 작성할 서식(forms)으로 가리킨 번호일 때만 인정한다
assert quotes.verified({1: ["도서관 회원증 발급 안내"]}, R, 3000) == set()
assert quotes.verified({1: ["도서관 회원증 발급 안내"]}, R, 3000, forms={1}) == {1}
assert quotes.verified({1: ["도서관 회원증 발급 안내 … 입니다"]}, R, 3000) == set()  # 제목에 본문 두어 글자를 "…"로 붙인 것도 마찬가지

# 3. 줄 거르기: 확인된 번호가 없는 줄과 번호 없는 줄을 빼고 목록 번호를 다시 매긴다
body = "요약입니다[1][2].\n\n1. 첫 단계[2]\n2. 둘째 단계[3]\n3. 셋째 단계[1]\n안내 문장입니다."
out, stats = quotes.filter_lines(body, {1})
assert out == "요약입니다[1].\n\n1. 셋째 단계[1]", out
assert stats == {"kept": 2, "dropped_unverified": 2, "dropped_uncited": 1, "dropped_sentences": 0, "stripped_citations": 1, "kept_openers": 0}, stats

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

# 3-3. 목록을 여는 줄: 번호가 없어도 바로 아래에서 1번부터 시작하는 목록의 항목이 남으면 함께 남긴다 (KEEP_OPENERS).
# 숫자가 든 줄, 두 문장인 줄, 긴 줄, 목록 가운데 낀 줄, 목록이 다 빠진 줄, 아래가 목록이 아닌 줄은 뺀다
assert quotes.filter_lines("누구나 신청할 수 있습니다. 서류는 다음과 같습니다.\n1. 신청서[1]", {1})[0] == "1. 신청서[1]"
assert quotes.filter_lines("수수료는 없습니다.서류는 다음과 같습니다.\n1. 신청서[1]", {1})[0] == "1. 신청서[1]"  # 빈칸 없이 붙인 두 문장
assert quotes.filter_lines("1. 신청서[1]\n참고로 수수료는 없습니다.\n2. 계획서[1]", {1})[0] == "1. 신청서[1]\n2. 계획서[1]"
assert quotes.filter_lines("가" * quotes.OPENER_MAX + " 다음과 같습니다.\n1. 신청서[1]", {1})[0] == "1. 신청서[1]"
for claim in ("주차는 무료이며 제출 서류는 다음과 같습니다.", "외국인은 신청할 수 없으며 서류는 아래와 같습니다.", "다음 달부터 전면 무료로 개방됩니다."):
    assert quotes.filter_lines(claim + "\n1. 신청서[1]", {1})[0] == "1. 신청서[1]", claim  # 여는 말에 주장을 붙였거나, "다음"이 다른 뜻이다
for opener in ("업체로 등록하려면 다음 서류를 제출해야 합니다.", "부두운영회사는 다음과 같은 절차를 통해 선정됩니다."):
    assert quotes.filter_lines(opener + "\n1. 신청서[1]", {1})[0] == opener + "\n1. 신청서[1]", opener
assert quotes.filter_lines("홍보관 예약은 단체로만 가능합니다.\n1. 신청서[1]", {1})[0] == "1. 신청서[1]"  # "다음"·"아래"·":"가 없으면 주장이다
assert quotes.filter_lines("제출 서류:\n1. 신청서[1]", {1})[0] == "제출 서류:\n1. 신청서[1]"
out, stats = quotes.filter_lines("제출 서류는 다음과 같습니다.\n\n1. 신청서[1]\n2. 계획서[2]", {1})
assert out == "제출 서류는 다음과 같습니다.\n\n1. 신청서[1]", out
assert (stats["kept"], stats["kept_openers"], stats["dropped_uncited"]) == (2, 1, 0), stats
assert quotes.filter_lines("제출 서류는 다음과 같습니다.\n1. 신청서[2]\n\n안내입니다[1].", {1})[0] == "안내입니다[1]."
assert quotes.filter_lines("감면율은 50%입니다.\n1. 신청서[1]", {1})[0] == "1. 신청서[1]"
assert quotes.filter_lines("안내 문장입니다.\n신청합니다[1].", {1})[0] == "신청합니다[1]."
# 앞 목록이 다 빠지면 그 목록을 여는 줄만 빠진다
assert quotes.filter_lines("서류는 다음과 같습니다.\n1. 신청서[2]\n\n절차는 아래와 같습니다.\n1. 접수[1]", {1})[0] == "절차는 아래와 같습니다.\n1. 접수[1]"
with patch.object(quotes, "KEEP_OPENERS", False):
    out, stats = quotes.filter_lines("제출 서류는 다음과 같습니다.\n\n1. 신청서[1]", {1})
    assert out == "1. 신청서[1]" and stats["dropped_uncited"] == 1, (out, stats)

# 3-4. 번호 옮기기: 구절이 적은 번호의 근거에는 없고 다른 근거에 글자 그대로 있으면
# 본문의 그 번호를 구절이 있는 근거 번호로 바꾼다 (MOVE_CITATIONS). 겹친 번호는 하나로 줄인다
Q1, Q2 = "사용료는 1,000원입니다", "신분증을 가지고 안내데스크에서"  # 둘 다 1번 근거에 있다
assert quotes.locate({1: [Q1], 2: [Q2], 9: ["가입 신청서를 작성합니다"]}, R, 3000) == {1: 1, 2: 1}
assert quotes.locate({2: ["어디에도 없는 구절입니다"]}, R, 3000) == {}
c = quotes.check("회원증을 발급받습니다[2].\n사용료를 냅니다[1][2].", Meta(quotes={1: [Q1], 2: [Q2]}, parsed=True), R, 3000)
assert c.text == "회원증을 발급받습니다[1].\n사용료를 냅니다[1]." and c.stats["moved"] == 2 and c.mapping == {1: 1}, c
# 같은 구절을 여러 번호에 적었으면(표 머리줄을 번호마다 되풀이) 옮기지 않는다: 어느 근거의 내용인지 알 수 없다
assert quotes.locate({1: [Q1], 2: [Q1]}, R, 3000) == {1: 1}
assert quotes.locate({1: [Q1], 2: [Q1 + "."]}, R, 3000) == {1: 1}  # 끝 마침표만 다른 것도 같은 구절이다
assert quotes.locate({2: [Q1], 3: [Q1]}, R + R[:1], 3000) == {3: 3}
assert quotes.locate({2: [Q1, Q1 + "."]}, R, 3000) == {2: 1}  # 한 번호에 마침표만 다르게 두 번 적은 것은 한 구절이다
# 한 문장의 나열에서 말을 바꿔 이어 붙인 구절로는 옮기지 않는다
LIST = [R[1], {"chunk": {"title": "항만 안내", "source_locator": LOC,
                         "text": "여수항 낙포부두 주차장은 무료, 광양항 중마부두 주차장은 유료로 운영합니다."}}]
assert quotes.locate({1: ["여수항 낙포부두 주차장은 유료로 운영합니다"]}, LIST, 3000) == {}
# 거의 그대로인 구절은 그런 근거가 딱 하나일 때만 옮긴다 (같은 글이 두 근거에 있으면 어느 근거인지 알 수 없다)
NEARQ = "회원증은 신분증을 가지고 안내데스크에서 발급받는다"
assert quotes.locate({2: [NEARQ]}, R, 3000) == {2: 1}
assert quotes.locate({2: [NEARQ]}, R + R[:1], 3000) == {}
assert quotes.locate({2: [NEARQ], 3: [NEARQ]}, R + R[1:], 3000) == {}  # 여러 번호에 똑같이 적은 구절
assert quotes.locate({2: [NEARQ]}, R, 3000, forms={2}) == {}
with patch.object(quotes, "NEAR", False):
    assert quotes.locate({2: [NEARQ]}, R, 3000) == {}
# 한 문장 안의 말을 바꿔 이어 붙인 구절로는 옮기지 않는다
PARK = [{"chunk": {"title": "주차 안내", "text": "주차장 이용 시간은 별도로 안내합니다.", "source_locator": LOC}},
        {"chunk": {"title": "항만 안내", "source_locator": LOC,
                   "text": "여수항 낙포부두 주차장은 무료로 운영하고, 광양항 중마부두 주차장은 유료로 운영합니다."}}]
assert quotes.locate({1: ["여수항 낙포부두 주차장은 유료로 운영합니다"]}, PARK, 3000) == {}
# 머리줄만 옮긴 구절로는 옮기지 않는다. 서식 번호도 옮기지 않는다
assert quotes.locate({2: ["도서관 회원증 발급 안내"]}, R, 3000) == {}
assert quotes.locate({2: [Q2]}, R, 3000, forms={2}) == {}
# 구절이 확인되지 않은 번호를 단 줄은, 다른 번호가 그 번호로 옮겨 와도 남지 않는다
c = quotes.check("지어낸 말입니다[1].\n회원증을 발급받습니다[2].", Meta(quotes={1: ["어디에도 없는 구절입니다"], 2: [Q2]}, parsed=True), R, 3000)
assert c.text == "회원증을 발급받습니다[1]." and c.stats["moved"] == 1 and c.stats["dropped_unverified"] == 1, c
assert quotes.move_citations("가[2]\n[1] 나[1] [1]", {1: 1, 2: 1}) == ("가[1]\n[1] 나[1]", 1)  # 겹친 번호는 줄 안에서만 줄인다
with patch.object(quotes, "MOVE_CITATIONS", False):
    c = quotes.check("회원증을 발급받습니다[2].", Meta(quotes={2: [Q2]}, parsed=True), R, 3000)
    assert c.empty and c.stats["moved"] == 0, c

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

# 9. 조건·범위 지키기 (RAG_SCOPE_RULE): 끄면 위 7번처럼 그대로, 켜면 지시와 질문 옆 요약이 붙는다 (구절 대조와 함께 켜도 둘 다)
import os  # noqa: E402

assert prompt.SCOPE_RULE not in prompt.system_prompt() and prompt.SCOPE_REMINDER not in prompt.build_messages(msgs, hits)[-1]["content"]
os.environ["RAG_SCOPE_RULE"] = "on"
try:
    assert prompt.system_prompt().endswith(prompt.SCOPE_RULE) and prompt.system_prompt(True).endswith(prompt.SCOPE_RULE + prompt.QUOTE_RULE)
    for quote in (False, True):
        asked = prompt.build_messages(msgs, hits, quote=quote)[-1]["content"]
        assert prompt.SCOPE_REMINDER in asked and asked.rstrip().endswith(")") and (prompt.QUOTE_REMINDER in asked) == quote
        assert asked.count("@@META)") == 0 and "마지막 줄에 @@META" + prompt.SCOPE_REMINDER in asked  # 닫는 괄호는 맨 끝에 하나
finally:
    del os.environ["RAG_SCOPE_RULE"]
assert hashlib.sha256(prompt.system_prompt().encode()).hexdigest() == SYSTEM_SHA
print("ok")
