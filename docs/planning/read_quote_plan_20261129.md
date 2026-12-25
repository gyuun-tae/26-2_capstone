# 동욱 버전(문서 통째 읽기 + 인용 구절 대조) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 스위치 두 개(`RAG_READ`, `RAG_QUOTE`)로 켜는 실험 버전을 만들고, 기준 구성과 같은 조건에서 4대 지표를 재서 팀에 알린다.

**Architecture:** 재정렬까지는 지금 코드 그대로 두고, 그 뒤에 "읽을 범위 넓히기"(`reader.py`)와 "인용 구절 대조"(`quotes.py`)를 끼운다. 둘 다 끄면 지금 코드 경로와 지시문이 글자 하나 다르지 않다. 구절 대조를 켜면 답을 모았다가 대조 뒤 한 번에 내보낸다.

**Tech Stack:** Python 3.12, FastAPI, SQLAlchemy(Neon pgvector), vLLM(Qwen3-32B-AWQ), 테스트는 이 저장소 방식(단언문 스크립트, `src/api`에서 `uv run python test_*.py`).

**Spec:** `docs/planning/read_quote_design_20261129.md` — 이 계획은 그 문서를 구현한다. 실행하는 사람은 둘 다 읽는다.

## Global Constraints

- 답변 모델 Qwen3-32B-AWQ, 컨텍스트 16,384토큰. 서버 설정은 바꾸지 않는다.
- 스위치 기본값: `RAG_READ=chunk`, `RAG_READ_CHARS=12000`(Task 7에서 4500으로 줄임), `RAG_QUOTE=off`. 기본값에서는 기존 테스트가 고치지 않고 통과해야 한다.
- 모든 측정에서 `RAG_LAW_NOTE=off`, `RAG_DEF_SCOPE=off`, `RAG_RERANK=on`, `RAG_GATE=on`, 색인 `bge-m3-dense-afcb8083efbe`.
- 평균 응답 시간: 같은 세션에서 잰 기준 구성 대비 **+1.5초 이내**. 넘으면 `RAG_READ_CHARS`를 줄인다.
- FAQ 75문항은 측정 전용. 지시문·규칙·예산은 개발 묶음(`evaluation/datasets/dev_questions_*.jsonl`)으로만 맞춘다. FAQ 결과를 본 뒤에는 고치지 않는다.
- FAQ 질문·정답·답변 원문은 Git에 올리지 않는다(`evaluation/private/` 밖에 두지 않는다). 문서에는 집계 숫자만 쓴다.
- 화면(`frontend/`), 응답 형식(`app/schemas.py`), Render·Neon 운영 설정은 건드리지 않는다.
- 작업 가지 `exp/read-quote`. push와 main 병합은 측정 뒤 동욱이 정한다.
- 저장소 말투: 주석·문서는 쉬운 한국어(판정, 재정렬, 근거, 확인 불가).

## Review Focus

1. **스위치를 끈 채 동작이 달라짐** — 지시문 글자, 근거 번호, 출처 순서가 변경 전과 같아야 한다 → Task 2·5 테스트.
2. **구절 대조 중 정리 줄이 잘리거나 깨짐**(출력 한도, GPU 끊김) — 답을 잃지 않고 그대로 내보내며 `format_fail`로 센다 → Task 2·5 테스트.
3. **번호를 다시 매긴 뒤 출처·서식 버튼이 어긋남** — 본문 [n], 출처 순서, 버튼 `source_ref`가 같은 근거를 가리켜야 한다 → Task 5 테스트.
4. **근거 5개가 이미 예산을 넘음** — 넓히지 않고 기존 5개를 그대로 읽힌다(덜 읽는 일 없음) → Task 3 테스트.
5. **되묻기·확인 불가 답이 구절이 없다는 이유로 막힘** — 구절 없이 통과해야 한다 → Task 5 테스트.

## 파일 구성

| 파일 | 맡는 일 |
|---|---|
| `src/api/app/quotes.py` (새) | 구절 대조, 줄 거르기, 번호 다시 매기기. 순수 함수만 |
| `src/api/app/reader.py` (새) | 읽을 범위 넓히기. 넓히는 규칙은 순수 함수, DB 읽기는 얇은 껍데기 |
| `src/api/app/prompt.py` | 근거 글 한 덩이 만들기(`evidence_text`) 분리, 구절 지시문, 정리 줄의 `quotes` 읽기 |
| `src/api/app/search.py` | 문서의 부모 청크 가져오기(`doc_chunks`) |
| `src/api/app/rag.py` | `Answer`에 측정 기록 칸 `trace` |
| `src/api/app/rag_real.py` | 스위치에 따라 끼우기 |
| `src/api/faq_answers.py`, `eval_dev.py`, `eval_local.py` | 구성 이름, 기록 칸 |
| `evaluation/judge_guide.md`, `judge_pack.py`, `judge_tally.py` (새) | 판정 지침, 판정 묶음 만들기, 집계 |
| `src/api/test_quotes.py`, `test_reader.py` (새), `test_rag_real.py` | 테스트 |
| `docs/handoff/38_read_quote.md` (새) | 실행 방법, 측정 결과 |

Task 2·3·4는 파일이 겹치지 않아 동시에 할 수 있다. Task 5는 2·3 뒤, Task 6은 5 뒤, Task 7·8은 GPU 서버가 켜져 있어야 한다.

---

### Task 1: 작업 가지 준비

**Files:** 없음(Git만)

- [ ] **Step 1:** `git switch -c exp/read-quote`
- [ ] **Step 2:** 커밋하지 않은 변경(`RAG_LAW_NOTE`·`RAG_DEF_SCOPE`: `app/prompt.py`, `app/search.py`, `eval_local.py`, `test_rag_real.py`, `docs/handoff/37_law_note_def_scope.md`, `evaluation/datasets/dev_questions_lawdef_v1.jsonl`)이 테스트를 통과하는지 본다.
  Run (`src/api`): `uv run python test_rag_real.py` → 오류 없이 끝남
- [ ] **Step 3:** 그 변경만 따로 커밋: `법령 근거 표시·정의 조문 범위 스위치 추가 (기본 off, 측정 전)`
- [ ] **Step 4:** 변경 전 지시문 값을 기록한다(Task 2의 "끄면 같음" 테스트에 쓴다).
  Run (`src/api`): `uv run python -c "import hashlib; from app import prompt; print(hashlib.sha256(prompt.system_prompt().encode()).hexdigest()); print(hashlib.sha256(prompt.REMINDER.encode()).hexdigest())"`
  두 값을 Task 2 테스트의 `SYSTEM_SHA`, `REMINDER_SHA`에 적는다.

---

### Task 2: 구절 대조 (`quotes.py`, `prompt.py`)

**Files:**
- Create: `src/api/app/quotes.py`, `src/api/test_quotes.py`
- Modify: `src/api/app/prompt.py` (`evidence()` 122–139행, `Meta`·`parse_meta` 214–249행, `system_prompt`·`build_messages`)

**Interfaces:**
- Produces (`app/prompt.py`):
  - `evidence_text(chunk: dict, limit: int) -> str` — `evidence()` 안에서 하던 "설명 줄 빼기 + 글자 상한 + `…(이하 생략)`"을 그대로 떼어 낸 것. `evidence()`는 이것을 부른다(출력 글자 동일).
  - `quote_enabled() -> bool` — `RAG_QUOTE`가 `on|1|true`
  - `Meta`에 칸 둘 추가: `quotes: dict[int, list[str]] = {}`, `parsed: bool = False`(정리 줄 JSON을 읽어 냈으면 True)
  - `system_prompt(quote: bool = False) -> str`, `build_messages(messages, hits, follow_up=False, language=None, quote: bool = False)` — `quote=True`일 때만 `QUOTE_RULE`과 예시·`REMINDER`의 구절 문구가 붙는다.
- Produces (`app/quotes.py`):
  - `MIN_QUOTE = 8` — 정규화한 구절의 최소 글자 수
  - `DROP_UNCITED = True` — 근거 번호 없는 줄도 뺀다
  - `quote_in(quote: str, text: str, paren: bool = False) -> bool`
  - `verified(quotes: dict[int, list[str]], reads: list[dict], limit: int) -> set[int]` — 구절이 하나라도 확인된 근거 번호(1부터)
  - `filter_lines(text: str, ok: set[int]) -> tuple[str, dict]` — 기록 칸 `{"kept", "dropped_unverified", "dropped_uncited"}`
  - `renumber(text: str) -> tuple[str, dict[int, int]]` — 처음 나온 순서대로 1부터, `{옛 번호: 새 번호}`
  - `class Checked(NamedTuple)`: `text: str`(다시 매긴 본문), `filtered: str`(거르기만 한 본문, 옛 번호), `mapping: dict[int, int]`, `stats: dict`, `format_fail: bool`, `empty: bool`
  - `check(text: str, meta: Meta, reads: list[dict], limit: int) -> Checked`

- [ ] **Step 1: 실패하는 테스트 쓰기** (`src/api/test_quotes.py`, 단언문 스크립트)

```python
from app import prompt, quotes
from app.prompt import Meta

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

# 7. 끄면 지시문이 변경 전과 글자까지 같다 (값은 Task 1 Step 4에서 적은 것)
import hashlib
SYSTEM_SHA, REMINDER_SHA = "<Task 1에서 기록>", "<Task 1에서 기록>"
assert hashlib.sha256(prompt.system_prompt().encode()).hexdigest() == SYSTEM_SHA
assert hashlib.sha256(prompt.REMINDER.encode()).hexdigest() == REMINDER_SHA
assert "quotes" not in prompt.system_prompt() and "quotes" in prompt.system_prompt(quote=True)
print("ok")
```

- [ ] **Step 2:** Run (`src/api`): `uv run python test_quotes.py` → `ModuleNotFoundError: app.quotes`로 실패
- [ ] **Step 3: `prompt.py` 고치기** — `evidence_text` 떼어 내기, `Meta`·`parse_meta`에 `quotes`·`parsed`, `quote_enabled`, `system_prompt(quote)`·`build_messages(..., quote)`.
  `quote=True`일 때 붙는 문구(개발 묶음을 보고 Task 7에서 다듬을 수 있다):

```python
QUOTE_RULE = """
구절 적기 (정리 줄의 quotes)
- 본문에 쓴 근거 번호마다, 그 근거에서 글자 그대로 옮긴 구절을 하나 적습니다. 예: "quotes": {"2": "신분증을 가지고 안내데스크에서 발급"}
- 구절은 그 문장의 내용을 뒷받침하는 부분으로 10~60자. 고쳐 쓰거나 요약하지 않습니다. 가운데를 줄일 때만 …를 씁니다.
- 되묻거나 답할 수 없을 때는 "quotes": {}
"""
QUOTE_REMINDER = " · 쓴 근거 번호마다 quotes에 원문 구절"
```
  답변 예시의 정리 줄도 `quote=True`일 때만 `"quotes": {"2": "…", "3": "…"}`가 든 것으로 바꾼다.
- [ ] **Step 4: `quotes.py` 쓰기** — `quote_in`은 팀 GG `C:\dev\aibc2026-gg\engine\flow2\flow.py` 60–105행의 정규화(`_SAME`, `_TAGS`, `_DROP`, `_ELLIPSIS`, `_ITEM`, `_ITEM_START`, `_PAREN`, `_nq`, `quote_in`)를 옮긴다. `verified`는 `prompt.evidence_text(chunk, limit)`(= LLM이 본 글)에 대고 `quote_in(q, t) or quote_in(q, t, paren=True)`로 본다. `check`는 `meta.parsed`가 거짓이면 `format_fail`, 아니면 `verified → filter_lines → renumber`.
- [ ] **Step 5:** Run: `uv run python test_quotes.py` → `ok`. `uv run python test_rag_real.py` → 오류 없음(기존 동작 유지)
- [ ] **Step 6:** 커밋: `인용 구절 대조 모듈과 구절 지시문 추가 (RAG_QUOTE, 기본 off)`

---

### Task 3: 읽을 범위 넓히기 (`reader.py`, `search.py`)

**Files:**
- Create: `src/api/app/reader.py`, `src/api/test_reader.py`
- Modify: `src/api/app/search.py`(끝에 함수 추가), `src/api/eval_local.py`(로컬 색인에서 같은 일을 하도록)

**Interfaces:**
- Consumes: `search.kind(chunk) -> "law"|"form"|"other"`, `search.chunk_languages(question) -> list[str]`
- Produces:
  - `search.doc_chunks(doc_ids: list[str], question: str = "") -> dict[str, list[dict]]` — 지금 `INDEX_VERSION`에서 그 문서들의 부모 청크(`parent_chunk_id` 없음)만, 질문 언어 제한(`chunk_languages`) 적용. 순서는 보장하지 않는다.
  - `reader.enabled() -> bool`(`RAG_READ == "doc"`), `reader.budget() -> int`(`RAG_READ_CHARS`, 기본 12000 → Task 7에서 4500)
  - `reader.order_key(chunk: dict) -> tuple` — 문서 안 원문 순서
  - `reader.expand(hits: list[dict], docs: dict[str, list[dict]], budget: int, limit: int = 3000) -> list[dict]` — 순수 함수. 더한 근거는 `{"chunk": c, "score": 0.0, "added": True}`
  - `async reader.read(hits: list[dict], question: str) -> list[dict]` — `doc_chunks`를 `asyncio.to_thread`로 부른 뒤 `expand`

**넓히는 규칙** (`expand`)
1. 글자 수는 `min(len(prompt.evidence_text(c, limit)), limit)`로 센다. `hits`는 항상 들어가고 먼저 센다.
2. 문서 순서 = `hits`에 처음 나온 순서. 문서 안은 `order_key` 순서. 결과 목록은 문서별로 묶여 나온다.
3. 먼저 법령이 아닌 문서(`kind == "other"`)를 순서대로: 나머지 청크가 남은 예산에 모두 들어가면 통째로 더한다. 안 들어가면 적중 청크의 **다음 청크 → 이전 청크** 순으로 번갈아 더하고, 한쪽이 예산에 안 들어가면 그쪽은 멈춘다.
4. 그다음 법령 조문(`kind == "law"`)을 순서대로: 적중 조문의 다음 조문 하나, 이전 조문 하나만. 예산에 들어갈 때만.
5. 법령 서식(`kind == "form"`)은 넓히지 않는다.
6. 같은 청크는 한 번만 넣는다.

- [ ] **Step 1: 실패하는 테스트 쓰기** (`src/api/test_reader.py`)

```python
from app import reader

def ch(cid, doc, n, **more):  # 글자 수 n짜리 청크. order_key가 seq를 쓰도록 fixture에서는 seq를 준다
    return {"chunk_id": cid, "doc_id": doc, "title": doc, "text": "가" * n, "seq": int(cid[1:]), **more}

def hit(c): return {"chunk": c, "score": 0.7}
def ids(reads): return [r["chunk"]["chunk_id"] for r in reads]

A = [ch("A0", "YGPA-001", 400), ch("A1", "YGPA-001", 500), ch("A2", "YGPA-001", 300)]
B = [ch("B0", "YGPA-002", 200), ch("B1", "YGPA-002", 200)]
L = [ch(f"L{i}", "LAW-001", 500, chunk_kind="article") for i in range(3, 8)]

# 1. 예산이 넉넉하면 문서 통째로, 문서 안은 원문 순서
assert ids(reader.expand([hit(A[1])], {"YGPA-001": A}, 12000)) == ["A0", "A1", "A2"]
# 2. 문서 순서는 근거가 처음 나온 순서
assert ids(reader.expand([hit(B[1]), hit(A[1])], {"YGPA-001": A, "YGPA-002": B}, 12000)) == ["B0", "B1", "A0", "A1", "A2"]
# 3. 통째로 안 들어가면 다음 → 이전 순으로, 안 들어가는 쪽은 멈춤 (500 + 300 = 800, 이전 400은 1000을 넘음)
assert ids(reader.expand([hit(A[1])], {"YGPA-001": A}, 1000)) == ["A1", "A2"]
# 4. 근거가 이미 예산을 넘으면 넓히지 않고 그대로
big = [ch(f"C{i}", f"YGPA-10{i}", 3000) for i in range(5)]
assert ids(reader.expand([hit(c) for c in big], {c["doc_id"]: [c, ch("C9", c["doc_id"], 100)] for c in big}, 12000)) == [f"C{i}" for i in range(5)]
# 5. 법령은 앞뒤 조문 하나씩만
assert ids(reader.expand([hit(L[2])], {"LAW-001": L}, 12000)) == ["L4", "L5", "L6"]
# 6. 법령이 아닌 문서를 먼저 넓힌다: 예산 1700 = 근거 1000 + A 나머지 700 → 법령 이웃 자리 없음
assert ids(reader.expand([hit(L[2]), hit(A[1])], {"LAW-001": L, "YGPA-001": A}, 1700)) == ["L5", "A0", "A1", "A2"]
# 7. 법령 서식은 넓히지 않는다. 더한 근거에는 added 표시
F = [ch("F0", "LAW-002", 300, chunk_kind="whole_form"), ch("F1", "LAW-002", 300, chunk_kind="article")]
assert ids(reader.expand([hit(F[0])], {"LAW-002": F}, 12000)) == ["F0"]
r = reader.expand([hit(A[1])], {"YGPA-001": A}, 12000)
assert [x.get("added", False) for x in r] == [True, False, True]
# 8. 같은 문서의 근거 둘, 문서 정보가 없는 경우
assert ids(reader.expand([hit(A[0]), hit(A[2])], {"YGPA-001": A}, 12000)) == ["A0", "A1", "A2"]
assert ids(reader.expand([hit(A[1])], {}, 12000)) == ["A1"]
print("ok")
```

- [ ] **Step 2:** Run: `uv run python test_reader.py` → `ModuleNotFoundError: app.reader`
- [ ] **Step 3: `reader.order_key` 정하기** — `data/index/bge-m3-dense-afcb8083efbe/chunks.jsonl`을 보고 문서 안 순서를 주는 값을 고른다(법령은 조문 키, 그 밖은 글자 위치, 위치가 없는 게시글·첨부는 청크 ID를 만든 순번: `scripts/29_process_site.py:150`). fixture의 `seq`가 있으면 그것을 먼저 쓴다. 실제 색인에서 문서 3개(법령, 홈페이지, 게시판)를 골라 순서가 원문과 맞는지 눈으로 확인하고, 그 확인을 `test_reader.py`에 로컬 색인이 있을 때만 도는 단언으로 남긴다.
- [ ] **Step 4:** `reader.expand`, `reader.read`, `search.doc_chunks` 구현. `eval_local.py`가 `search.search`를 로컬 색인으로 바꿔 끼우는 자리에서 `search.doc_chunks`도 같은 방식으로 바꿔 끼운다.
- [ ] **Step 5:** Run: `uv run python test_reader.py` → `ok`
- [ ] **Step 6:** 커밋: `문서 통째 읽기 모듈 추가 (RAG_READ, 기본 chunk)`

---

### Task 4: 판정 도구 (GPU 없이)

**Files:**
- Create: `evaluation/judge_guide.md`, `evaluation/judge_pack.py`, `evaluation/judge_tally.py`

**Interfaces:**
- Produces:
  - `judge_pack.py --answers <jsonl...> --index-dir data/index/<색인> --out evaluation/private/ygpa_faq/judge/` → `packets.jsonl`(줄마다 `{"packet", "question", "answer", "answer_type", "evidence": [{"n", "title", "text"}]}`, 순서 섞음, 구성 이름 없음)과 `key.json`(`{packet: {"config", "id"}}`)
  - 판정 결과 `verdicts.jsonl`: `{"packet", "citation": "supported"|"partial"|"unsupported"|"none", "hallucination": 0|1, "reason": str}`
  - `judge_tally.py --answers <jsonl...> --key key.json --verdicts verdicts.jsonl --out <xlsx>` → 구성별 표

- [ ] **Step 1: `judge_guide.md`** — `C:\dev\수업\capstone\docs\FAQ_V1_V2_4대지표_평가.xlsx` 「평가 기준」 시트의 정의를 그대로 옮긴다:
  - 인용 판정: 원문이 답의 주요 사실 주장을 **모두** 뒷받침하면 `supported`, 일부만이면 `partial`, 아니면 `unsupported`. 인용이 없는 미확답·확인 질문은 `none`(분모 제외).
  - 환각: 근거에 없는 사실 단정, 또는 원문의 대상·수치·조건 왜곡이 하나라도 있으면 1. 질문에 덜 답한 것 자체는 환각이 아니다. 단순 열거 누락과 적용 범위를 바꾸는 조건 누락을 구분한다. 미확답은 사실 단정이 없으면 0.
  - 범위: 주어진 근거에 대한 충실성만 본다. 실제 최신 사실인지는 보지 않는다.
  - 판정마다 사유 한두 문장.
- [ ] **Step 2: `judge_pack.py`** — 근거 글은 답변 줄의 `source_chunks`(화면에 보인 출처, 본문 [n]과 같은 순서)를 색인의 `chunks.jsonl`에서 찾아 `prompt.evidence_text`와 같은 상한으로 넣는다. 섞는 씨앗은 인자로 받는다(기본 20261129).
- [ ] **Step 3: `judge_tally.py`** — 구성별: 답변/확인 불가/되묻기 수, 인용 있는 답변 수, 완전 지지 수, 인용 정확도, 환각 답변 수, 환각률(분모 75), 평균·P95 응답(`정렬값[min(int(n*0.95), n-1)]`), 평균 첫 출력, `format_fail` 수, 뺀 줄 수.
- [ ] **Step 4: 합성 자료로 확인** — FAQ가 아닌 가짜 답변 3줄 × 구성 2개로 `judge_pack → (손으로 쓴 verdicts) → judge_tally`를 돌려, 인용 정확도 1/2 = 0.5, 환각률 1/3이 나오는지 본다. 이 확인을 `evaluation/test_judge.py`로 남긴다.
- [ ] **Step 5:** 커밋: `인용·환각 판정 도구 추가 (지침, 판정 묶음, 집계)`

---

### Task 5: 조립 (`rag_real.py`, `rag.py`)

**Files:**
- Modify: `src/api/app/rag.py`(`Answer` 73–82행), `src/api/app/rag_real.py`(`tokens()` 195–257행), `src/api/test_rag_real.py`(끝에 18번부터 추가)

**Interfaces:**
- Consumes: Task 2의 `prompt.quote_enabled`, `build_messages(..., quote=)`, `quotes.check`; Task 3의 `reader.enabled`, `reader.read`
- Produces: `Answer.trace: dict`(기본 빈 사전). 칸: `read_chunks: list[str]`, `read_chars: int`, `quotes: {"total", "verified", "kept", "dropped_unverified", "dropped_uncited", "format_fail": bool, "blocked": bool}`. `timings`에 `read_s` 추가.

**요구 사항**
1. 재정렬 뒤 `reads = await reader.read(hits, query) if reader.enabled() else hits`. 그 뒤 `hits`를 쓰던 곳(출처, 거르개 개수, 연락처 가림, `build_messages`, 판정, `build_actions`, `online_port_mis_ref`, `violations`)은 모두 `reads`를 받는다.
2. `RAG_QUOTE`가 꺼져 있으면 지금처럼 조각을 바로 내보낸다.
3. 켜져 있으면 같은 거르개를 거친 조각을 모으기만 하고, 생성이 끝난 뒤:
   - 유형이 답변이 아니면(되묻기, 확인 불가) 모은 글을 그대로 한 번에 내보낸다.
   - `check(...)`가 `format_fail`이면 모은 글을 그대로 내보낸다. 출처는 `reads` 전체.
   - `empty`면 판정이 막았을 때와 같게: 출처 비움, 유형 확인 불가, 대표전화 버튼, 확인 불가 문구.
   - 아니면 `build_actions`는 **옛 번호** 본문(`filtered`)과 `reads`로 정하고, 버튼의 `source_ref`와 Port-MIS 안내 문구의 번호를 `mapping`으로 바꾼다. 출처는 `mapping` 순서의 근거만. 본문은 `text`(새 번호)를 한 번에 내보낸다.
4. 날짜 누락 안내·Port-MIS 안내 덧붙이기는 지금 순서대로, 걸러진 본문 기준으로.

- [ ] **Step 1: 실패하는 테스트 쓰기** (`test_rag_real.py` 끝, 기존 `run`·`HITS` 사용. 환경 변수는 `patch.dict(os.environ, {...})`)

```python
META = '@@META {"type": "answer", "options": [], "actions": [], "forms": %s, "quotes": %s}'
Q1, Q2 = "Port-MIS로 신고", form["text"][:20]  # 각 근거 글에 있는 구절. Q2는 fixture를 보고 LLM에 가는 글에 실제로 있는 8자 이상 구절로 고른다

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

# 23. 문서 통째 읽기: 더한 근거가 [3]으로 LLM에 가고 인용할 수 있다
extra = html_text | {"chunk_id": "h2", "text": "추가 안내 문단입니다."}
with patch.dict(os.environ, {"RAG_READ": "doc"}), patch.object(search, "doc_chunks", lambda docs, q="": {html_text["doc_id"]: [HITS[0]["chunk"], extra]}):
    ev = run("선박제원 신고는?", ["추가 안내입니다[2].\n", '@@META {"type": "answer", "options": [], "actions": [], "forms": []}'])
assert "추가 안내 문단입니다." in calls["chat"][-1][-1]["content"]
assert "h2" in [s["chunk_id"] for s in ev[-2][1]]
```
  (23번: `html_text`와 `form`은 문서가 다르므로 넓힌 뒤 순서는 h1, h2, f1이고 [2]가 더한 근거다.)
- [ ] **Step 2:** Run: `uv run python test_rag_real.py` → 18번에서 실패
- [ ] **Step 3:** `rag.py`에 `trace`, `rag_real.py`에 위 요구 사항 구현
- [ ] **Step 4:** Run: `uv run python test_rag_real.py`, `uv run python test_quotes.py`, `uv run python test_reader.py`, 그 밖의 `src/api/test_*.py` 전부 → 오류 없음
- [ ] **Step 5:** 커밋: `읽기 범위·구절 대조 스위치를 답변 조립에 연결`

---

### Task 6: 측정 스크립트

**Files:**
- Modify: `src/api/faq_answers.py`(`VERSIONS` 24–27행, `run_one` 반환 61–69행), `src/api/eval_dev.py`(결과 기록 부분)

- [ ] **Step 1:** `faq_answers.py`의 `VERSIONS`에 구성을 더한다. 공통값 `BASE = {"RAG_RERANK": "on", "RAG_GATE": "on", "RAG_LAW_NOTE": "off", "RAG_DEF_SCOPE": "off"}`.

| 이름 | `RAG_READ` | `RAG_QUOTE` | 그 밖 |
|---|---|---|---|
| `base` | chunk | off | |
| `read` | doc | off | |
| `quote` | chunk | on | |
| `readquote` | doc | on | |
| `base_nogate` | chunk | off | `RAG_GATE=off` (팀 숫자와 잇기 위한 선택 구성) |

- [ ] **Step 2:** 결과 줄에 `"read_chunks": result.trace.get("read_chunks", [])`, `"trace": result.trace`를 더한다. `searched_chunks`는 지금처럼 재정렬 상위 5개다(바꾸지 않는다).
- [ ] **Step 3:** `eval_dev.py` 보고서의 문항 기록에 `trace`를 더하고, 요약에 `format_fail` 수·뺀 줄 수·확인 불가 수·평균 `total_s`를 더한다.
- [ ] **Step 4:** GPU 없이 확인: `uv run python faq_answers.py --help`에 새 이름이 보이고, `test_rag_real.py`가 통과한다.
- [ ] **Step 5:** 커밋: `측정 스크립트에 읽기·구절 구성과 기록 칸 추가`

---

## Task 1~6 구현 결과 (2026-11-29)

Task 1~6은 가지 `exp/read-quote`에 구현했다. 단계마다 검토를 거쳤고, 끝에 가지 전체 검토와 한 차례 수정을 했다. GPU 없이 도는 테스트는 모두 통과한다. Task 7·8은 아직 하지 않았다.

**테스트 실행**
- `src/api`에서: `PYTHONIOENCODING=utf-8 uv run python <파일>` — `test_rag_real.py`, `test_quotes.py`, `test_reader.py`, `test_eval_summary.py`, `test_api.py`, `test_rerank.py`, `test_sources.py`
- `cd src/api && PYTHONIOENCODING=utf-8 uv run --with openpyxl python ../../evaluation/test_judge.py`
- 저장소 루트에서: `uv run --no-project --with openpyxl python evaluation/test_score_faq.py`

**계획과 달라진 점**
- 구절 대조는 줄뿐 아니라 **문장** 단위로도 뺀다(`quotes.DROP_SENTENCES = True`). 한 줄에 두 문장이 있고 한쪽 구절만 확인되면, 확인 안 된 번호만 달린 문장을 뺀다. 기록 칸 `dropped_sentences`, `stripped_citations`가 늘었다. 끄려면 상수를 `False`로.
- 목록 번호 다시 매기기는 진짜 목록(1부터 차례로 이어지는 번호)에만 한다. 줄 머리의 날짜(`2026. 3. 1.부터`)는 건드리지 않는다.
- `trace`에 `read_added`(읽기에서 더한 조각 수), `read_error`(읽기가 실패했을 때 오류 이름)가 있다. 읽기가 실패하면 기준 구성과 같은 근거로 답하므로, **`read`·`readquote` 측정에서 `read_error`가 하나라도 있으면 그 실행은 쓰지 않는다.**
- `reader.order_key`는 법령 별표·서식 키(`annex-…`, `form-…`)와 표 행 순서를 다룬다. 실제 색인의 모든 문서로 확인하는 테스트가 있다.
- `eval_dev.py`의 숫자·연락처·인용 번호 점검은 모델이 실제로 읽은 근거(`reads`) 기준이다. 요약 함수는 `src/api/eval_summary.py`로 옮겼다(`eval_dev`를 불러오면 `.env`가 필요해서).
- `faq_answers.py`: 결과 파일 첫 줄에 `RAG_READ_CHARS`·`RAG_CHUNK_CHARS`·`RAG_K`도 적는다. 이어서 실행할 때 색인·설정이 첫 줄과 다르면 멈춘다. 끝에 `error`가 있는 줄을 알려 준다.
- 판정 도구는 조용히 넘어가지 않고 멈춘다: `error`가 있는 답변 줄, 구성마다 다른 문항 집합, 겹치는 파일 이름·id, 잘못된 판정 값, 판정과 답변이 안 맞는 경우(`[n]`이 없는데 인용 판정이 있음 등).
- 판정 지침에 정한 것: 답변형인데 `[n]`이 없는 답은 인용 판정 `none`(분모 제외), 환각은 그대로 판정. 인용 판정은 주장에 붙은 `[n]` 근거 기준, 환각 판정은 묶음의 근거 전체 기준. 알려진 한계(구성마다 근거 개수가 다름)도 지침에 적었다.
- 테스트 19·23의 자료는 계획과 다르다(계획의 fixture 가정이 틀렸다: 앞 20자는 설명 줄이라 모델에 가지 않고, 두 fixture의 문서 ID가 같았다).

**아직 확인 못 한 것 (Task 7에서 먼저 볼 것)**
- `search.doc_chunks`의 Postgres SQL은 DB 없이 실행해 보지 못했다. `RAG_READ=doc` 첫 실행에서 `trace.read_error`가 없는지, `read_added`가 0보다 큰 문항이 있는지 본다.
- `faq_answers.py`·`eval_dev.py`의 실제 실행(서버·DB 필요).
- `format_fail`이 많으면 `MAX_TOKENS = 1024`부터 본다(구절이 답과 출력 한도를 나눠 쓴다).
- 구절 예시(`prompt.QUOTE_EXAMPLE`)의 구절은 예시 답 줄에서 가져온 것이다. 지시문을 다듬을 때 함께 본다.

**측정 전에 확인할 것 (Task 8)**
- 네 구성 파일의 문항이 같은 75개인지, `error` 줄이 없는지, 문항별 `searched_chunks`가 네 파일에서 같은지, 첫 줄의 색인·커밋이 같은지, `read_error`가 0인지.
- 실행 로그에 `재정렬 실패`, `답변 전 판정 실패`, `읽을 범위 넓히기 실패`가 없는지.
- 판정자에게는 `packets.jsonl`과 `judge_guide.md` 사본만 넘긴다(`judge_pack.py --key`로 대응표를 다른 폴더에).
- 결과 표 옆에 적을 것: 묶음의 근거는 화면에 보인 출처라 구성마다 개수가 다르고, 구절 구성은 더 적은 근거로 판정받는다.

---

### Task 7: 개발 묶음으로 맞추기와 동결 (GPU 필요)

**준비:** GPU 서버를 켜고 `.env`의 `GPU_URL`을 새 터널 주소로 바꾼다(`infra/gpu_server/README.md`). 이 단계는 동욱이 한다.

- [x] **Step 1: 한도 확인** — `RAG_READ=doc RAG_QUOTE=on`으로, 근거가 예산을 꽉 채우는 개발 질문 3개를 돌려 컨텍스트 초과 오류가 없는지 본다. 오류가 나면 `RAG_READ_CHARS`를 1000씩 내린다.
- [x] **Step 2: 기준 재기** — 개발 묶음(`docs/handoff/31_answer_gate.md`가 쓴 8묶음 141문항)을 `base` 설정으로 `eval_dev.py --label base-<날짜>`.
- [x] **Step 3: 세 구성 재기** — `read`, `quote`, `readquote` 설정으로 같은 묶음을 차례로.
- [x] **Step 4: 통과 조건 보기**
  - 평균 `total_s` ≤ 기준 + 1.5초 (넘으면 `RAG_READ_CHARS` 줄임)
  - `format_fail` ≤ 답변 유형 문항의 2% (넘으면 `QUOTE_RULE` 문구·예시를 다듬음)
  - 확인 불가 수가 기준보다 문항 수의 5%를 넘게 늘지 않음 (넘으면 뺀 줄을 읽어 `MIN_QUOTE`·`DROP_UNCITED`·구절 문구를 봄)
  - 유형·필수 언급·금지어 검사가 기준보다 나빠진 문항을 읽고 원인을 적음
- [x] **Step 5:** 고쳤으면 Step 3–4를 다시. 고친 내용과 까닭을 `docs/handoff/38_read_quote.md`에 적는다.
- [x] **Step 6: 동결** — 커밋하고 해시를 `38_read_quote.md`에 적는다. 이 뒤로는 코드·지시문·예산을 바꾸지 않는다.

**Task 7 결과 (2026-11-29)** — 자세한 숫자와 까닭은 `docs/handoff/38_read_quote.md`.
- 읽기 예산 12,000 → 4,500자. 구절 대조는 GG `quote_in` 대신 `quote_exact` + 엄격한 `quote_near`, 번호 옮기기, 목록 여는 줄 살리기를 더했다(검토 3회).
- 통과 조건: 시간(read +0.28, quote +0.95, readquote +1.10초)과 형식 실패(각 1건)는 통과. **확인 불가 조건은 quote 22건·readquote 23건으로 못 맞췄다(한도 15).** 모델이 구절을 글자 그대로 옮기지 못해서이고, 대조를 풀면 지어낸 구절이 통과하므로 그대로 굳혔다.
- 이 뒤로 코드·지시문·예산을 바꾸지 않는다.

---

### Task 8: FAQ 측정, 판정, 알리기 (GPU 필요)

- [x] **Step 1: 답 모으기** — FAQ가 아닌 질문 하나로 예열한 뒤, 차례로(동시에 돌리지 않는다):
  `uv run python faq_answers.py --version base --index bge-m3-dense-afcb8083efbe` → `read` → `quote` → `readquote` → (선택) `base_nogate`
- [x] **Step 2: 자동 지표** — `evaluation/score_faq.py --golden <afcb 기준 골든셋> --answers <다섯 파일>`. 어느 골든셋 파일이 afcb 기준(확정 45문항)인지는 `docs/handoff/36_collection_v1_1.md` 36–45행으로 확인한다.
- [x] **Step 3: 판정 묶음** — `judge_pack.py --answers <네 구성 파일> --index-dir data/index/bge-m3-dense-afcb8083efbe`
- [x] **Step 4: 판정** — Claude가 `judge_guide.md`만 보고 `packets.jsonl`을 판정해 `verdicts.jsonl`을 쓴다. 판정하는 쪽에는 `key.json`과 구성 이름을 주지 않는다.
- [x] **Step 5: 맞춰 보기** — 팀이 판정한 V2 답변 75개(`docs/FAQ_V1_V2_4대지표_평가.xlsx` 「V2 평가」)를 같은 지침으로 다시 판정해 인용 판정·환각 일치율을 낸다. 그 답의 근거 청크 글이 로컬 색인에 없으면 건너뛰고 그 사실을 적는다.
- [x] **Step 6: 집계** — `judge_tally.py` → 구성별 표. `docs/handoff/38_read_quote.md`에 표(집계 숫자만), 측정 조건, 팀 측정과 다른 점(골든셋 45문항, 판정자, 색인, 서버), 일치율, 알려진 한계(첫 출력 시간, AI 1인 판정)를 적는다.
- [x] **Step 7: 팀에 알리기** — 카톡방에 올릴 글 초안을 쓴다: 무엇을 만들었나, 네 구성 표, 어떻게 쟀나, 분류기 버전도 같은 판정 지침으로 재자는 제안. 보내는 것은 동욱이 한다.
- [x] **Step 8:** 커밋: `읽기·구절 대조 측정 결과와 인수인계 38`

**Task 8 결과 (2026-11-30)** — 자세한 숫자는 `docs/handoff/38_read_quote.md` 「FAQ 측정 결과」.
- 인용 정확도 / 환각률: base 62.3% / 28.0%, read 65.6% / 26.7%, quote 70.6% / 18.7%, readquote 67.3% / 21.3%. 답변 수 61 / 61 / 51 / 53, 평균 응답 6.25 / 6.17 / 7.19 / 7.47초.
- 구절 대조는 환각 답변을 줄이지만(21 → 14) 답변도 줄고(61 → 51) 「지지되고 환각 없는 답변」 수는 늘지 않았다(38 → 36). 넓게 읽기는 차이가 없다. 75문항으로는 차이가 확실하다고 하기 어렵다(부호 검정 p≈0.17).
- Step 4는 설계의 「AI 1인」과 달리 Claude 여러 개(같은 모델·지침, 13묶음)가 구성을 가린 채 판정했다. Step 5 맞춰 보기는 했다: 팀 V2 판정과 완전 지지 여부 45/49, 환각 72/75 일치.
- Step 7의 알림 글은 초안만 썼고 보내는 것은 동욱이 한다. push·main 병합도 동욱이 정한다.

---

## 설계 문서와 맞춰 본 결과

| 설계 절 | 맡는 Task |
|---|---|
| 5.1 스위치 | 2, 3, 5 |
| 5.2 문서 통째 읽기 | 3, 5 |
| 5.3 인용 구절 대조(형식 실패 처리 포함) | 2, 5 |
| 6 건드리는 곳 | 2–6 |
| 7 측정(가진 자료로 먼저, 판정, 맞춰 보기) | 4, 6, 7, 8 |
| 8 만드는 사람이 정할 것 | 3(순서), 7(예산·문구·구절 길이·넓히기에서 뺄 종류) |
| 9 열려 있는 것 | 1(가지·미커밋 변경), 7(GPU), 8(팀에 알리기) |
