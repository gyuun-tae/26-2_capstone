# 03 동욱 모델 — 질문 하나가 답이 되기까지

> 이 문서는 **다진·아현**이 "동욱 모델"(`src/api`의 질문 → 검색 → 답변 파이프라인)을 읽고, 이해하고, 남에게 설명할 수 있게 쓴 것이다.
> 코드 기준: 브랜치 `exp/dev-judge`, 커밋 `8c5966a` 무렵(2026-12-04). 숫자는 모두 저장소 문서에서 옮겼고 링크를 달았다.

## 3줄 요약

1. 질문을 **bge-m3로 벡터**로 바꿔 Neon(pgvector)에서 근거 5개를 찾고, **bge-reranker로 순서를 다시** 정한 뒤, **Qwen3-32B가 근거 번호 [n]을 붙여** 답한다.
2. 답을 막는 장치가 셋 있다. **점수 문턱**(LLM 부르기 전), **관문**(따로 된 LLM이 "근거가 질문을 다루나"를 판정), **구절 대조**(답이 적은 원문 구절을 코드가 근거와 글자로 맞춰 봄).
3. 잠정 채택 구성은 `quote_gs`(구절 대조 + 관문 대상·항목 지시문)다. 환각과 인용은 나아졌지만 **답을 덜 하고 첫 출력이 늦다.** 코드 기본값은 아직 꺼져 있다.

## 4편 사이의 위치

| 문서 | 내용 |
|---|---|
| [README.md](README.md) | 팀 공유 문서 목차 |
| [01_project_overview.md](01_project_overview.md) | 프로젝트 전체 흐름 (수집 → 청크 → 색인 → 서비스) |
| [02_metrics.md](02_metrics.md) | 평가 지표 (Hit@5, 인용 정확도, 환각률 등) |
| **03 (이 문서)** | 동욱 모델의 답변 파이프라인 |
| [04_db_and_v3_results.md](04_db_and_v3_results.md) | 새 DB와 V3 전후 성능 |

지표의 정의는 02, DB 구성과 전후 숫자는 04에서 본다. 여기서는 깊이 다루지 않는다.

---

## 1. 질문 하나가 답이 되기까지

### 1.1 순서도

```text
화면(FE) ─ POST /chat ─▶ main.py:chat ─▶ rag.py:answer ─(RAG_MODE=real)─▶ rag_real.py:answer
                                                                            │
 ① 언어 판별 (한·영·일·중) ◀──────────────────────────────────────────────────┘
 ② 검색용 질문 만들기 (짧으면 앞 질문을 붙임)
 ③ 임베딩 bge-m3 ──(GPU 서버에 안 닿음)──▶ "GPU 꺼짐" 안내 + 대표전화, 끝
 ④ 벡터 검색 (문서당 2개, 법령 조문 2개, 법령 서식 1개, 자식 항 → 부모 조문)
 ⑤ 확인 불가 문턱: 1위 점수 < 0.48 ? ──(약함)──▶ 앞 질문 붙여 재검색 ──(그래도 약함)──▶ unknown, 끝
 ⑥ 재정렬 bge-reranker (RAG_RERANK=on일 때)
 ⑦ 읽을 범위 넓히기 (RAG_READ=doc일 때, 기본 꺼짐)
 ⑧ 지시문 + 근거 + 질문 조립
 ⑨ 답 생성 Qwen3-32B ─┬─ 동시에 ─▶ ⑩ 관문 (RAG_GATE=on일 때) ──(없음)──▶ 생성 멈춤, unknown, 끝
                       │                (있음·오류·시간 초과 → 통과)
                       ▼
 ⑪ 화면 내보내기 전 거르기 (정리 줄 숨김, 없는 번호·지어낸 연락처 가림)
 ⑫ 답 종류 정하기 (answer / clarify / unknown)
 ⑬ 구절 대조 (RAG_QUOTE=on일 때) ──(남는 줄 없음)──▶ unknown
 ⑭ 버튼·출처 정리, 날짜·Port-MIS 안내 덧붙이기
 ⑮ SSE로 token → sources → done, 로그 저장
```

### 1.2 단계 표

| # | 무엇을 하나 | 어디 (`경로:함수`) | 주요 설정값 | 왜 넣었나 |
|---|---|---|---|---|
| ① | 질문 글자 종류를 세어 언어를 정한다. 모델 호출 없음. 판단이 안 되면 앞 질문 언어 → 화면에서 고른 언어 → 한국어 순 | `app/lang.py:of_messages`, `detect` | 한·영·일·중 | [34](../handoff/34_multilingual.md) |
| ② | 15자보다 짧은 답(되묻기 선택지 등)이면 앞 질문을 붙여 검색한다 | `app/rag_real.py:search_query`, `app/prompt.py:effective_question` | `SHORT_QUESTION=15` | — |
| ③ | 질문을 벡터로. 첫 GPU 호출이라 여기서 실패하면 "GPU 꺼짐" 안내와 대표전화를 낸다(`error="gpu_unavailable"`). 설정 누락(`GpuConfigError`)은 오류로 드러낸다 | `app/gpu.py:embed` | 모델 `bge-m3` | [28](../handoff/28_rerank.md) 끝(GPU 꺼진 시간 접속 로그) |
| ④ | pgvector 코사인 거리로 후보를 고른다. SQL 한 번에 ⓐ 자식 청크(항)는 부모 조문으로 합치고 ⓑ 문서당 상한 ⓒ 법령 조문·법령 서식 상한을 건다 | `app/search.py:search` (SQL `SQL`) | `K=5`, `MAX_PER_DOC=2`, `MAX_LAW=2`, `MAX_FORM=1`. 재정렬을 켜면 후보 `2×15=30`개를 법령 상한 없이 받는다 | 법령 상한 [22](../handoff/22_laws.md), 법령 서식 [27](../handoff/27_law_forms.md)·[30](../handoff/30_r10_pass_forms.md), 부모-자식 [32](../handoff/32_small_to_big.md) |
| ④-1 | 질문에 따라 빼는 문서: 통과선박 문서(`YGPA-028`, `YGPA-030`)는 질문에 "통과"가 있을 때만. "출입 신고"를 묻고 질문에 "출입증"이 없으면 출입증 서식 4개를 뺀다 | `search.py:excluded_docs` | `SCOPED_DOCS`, `PASS_FORMS` | [30](../handoff/30_r10_pass_forms.md) |
| ④-2 | 한국어 질문엔 한국어 청크만, 외국어 질문엔 한국어 + 그 언어 청크(한자만 쓴 질문은 일·중 둘 다, 언어를 못 가리면 네 언어 모두) | `search.py:chunk_languages` | — | [34](../handoff/34_multilingual.md) |
| ④-3 | 뜻을 묻지 않는 한국어 질문이면 법령 `제n조(정의)` 조문을 뺀다 | `search.py:skip_definitions` | `RAG_DEF_SCOPE` 기본 off | [37](../handoff/37_law_note_def_scope.md) |
| ⑤ | **벡터 1위 점수**가 문턱보다 낮고, 질문의 영문 용어(Port-MIS 등)가 근거에 글자로 없으면 "약함". 약하면 앞 질문을 붙여 한 번 더 찾는다. 그래도 약하거나, 다른 항만만 묻는 질문(부산·인천 등 + 여수·광양 언급 없음)이면 **LLM을 부르지 않고** unknown | `rag_real.py:answer` 안 `weak`, `term_match`, `other_port_only` | `UNKNOWN_THRESHOLD=0.48` | [19](../handoff/19_unknown_threshold.md) |
| ⑥ | 후보 앞 15개를 질문과 한 쌍으로 다시 채점한다. 재정렬 점수와 벡터 점수를 반반 섞고, 법령 상한을 다시 건 뒤 5개. 자식 항이 걸린 후보는 그 항 글만 읽힌다. 실패·5초 초과면 벡터 순서 | `app/rerank.py:rerank`, `select`, `by_vector` | `N=15`, `WEIGHT=0.5`, `TIMEOUT=5.0`, `TRUNCATE=1024` 토큰 | [28](../handoff/28_rerank.md), [31](../handoff/31_answer_gate.md)(1024토큰), [33](../handoff/33_site_expansion.md)(10→15) |
| ⑦ | 같은 문서의 이웃 조각을 글자 예산 안에서 더한다. 법령이 아닌 문서부터, 법령은 앞뒤 조문 하나씩만, 법령 서식은 넓히지 않는다. 실패하면 원래 근거로 답한다 | `app/reader.py:read`, `expand` | `RAG_READ=chunk`(기본, 꺼짐), `READ_CHARS=4500` | [38](../handoff/38_read_quote.md) |
| ⑧ | 지시문(규칙 9개, 형식 예시) + 최근 대화 6개 메시지 + `[근거]` + `[질문]` + 끝 요약 줄. 근거 머리엔 제목·위치·날짜, 지난 기한이 있으면 "기한 지난 조항 있음"을 붙인다. 이용 제한 공지(※), "작년·올해" 같은 상대 날짜, 외국어 질문이면 한 줄씩 더 짚는다 | `app/prompt.py:build_messages`, `system_prompt`, `evidence` | `CHUNK_CHARS=3000`(근거당), `HISTORY=6` | [19](../handoff/19_unknown_threshold.md)(형식), [31](../handoff/31_answer_gate.md)(9번 규칙) |
| ⑨ | Qwen3-32B로 스트리밍 생성. 생각 출력(thinking)은 끈다. 답 끝에 `@@META {...}` 정리 줄을 쓰게 한다 | `app/gpu.py:chat_stream` | `qwen3-32b`, `MAX_TOKENS=1024`, `TEMPERATURE=0.1` | — |
| ⑩ | **관문.** 생성과 **동시에** 판정 모델에 "있음/없음"만 묻는다. 판정이 나올 때까지 생성 조각은 화면에 안 보내고 모아 둔다. 없음 → 생성 멈추고 unknown + 대표전화 | `app/gate.py:answerable`, `hold`, `Blocked` | `RAG_GATE` 기본 off, 모델 `gate-llm`(Qwen3-14B), `TIMEOUT=8.0`, `MAX_TOKENS=12`, 온도 0 | [31](../handoff/31_answer_gate.md) |
| ⑪ | 화면에 나가기 전 거르기: 정리 줄 숨김 → 구분선(---) 지움 → 근거 수를 넘는 번호 지움 → "[근거]" 이름표를 "확인한 공식 자료"로 → 근거에 없는 전화·이메일·URL 가림. 중국식 마침표 "。"는 "."로 | `prompt.py:MetaFilter`, `RuleLineFilter`, `CitationFilter`, `EvidenceWordFilter`, `ContactFilter` | — | [19](../handoff/19_unknown_threshold.md), [31](../handoff/31_answer_gate.md) |
| ⑫ | 정리 줄의 `type`을 읽는다. 선택지 없는 clarify는 answer로. 본문에 "답을 확정하기 어렵습니다"가 있거나 200자 이하 답이 "근거에 … 없습니다" 꼴이면 unknown으로 | `prompt.py:parse_meta`, `rag_real.py:answer` | `UNKNOWN_PHRASE`, `NO_EVIDENCE_MAX=200` | [19](../handoff/19_unknown_threshold.md) |
| ⑬ | **구절 대조.** 답을 다 모은 뒤 구절을 근거와 맞춰 보고, 확인 안 된 번호의 줄·문장을 뺀 다음 번호를 1부터 다시 매긴다 | `app/quotes.py:check` (`locate` → `move_citations` → `filter_lines` → `renumber`) | `RAG_QUOTE` 기본 off | [38](../handoff/38_read_quote.md), [설계](../planning/read_quote_design_20261129.md) 5.3 |
| ⑭ | 버튼: unknown이면 대표전화, answer면 "작성할 서식"(정리 줄 `forms`)이면서 본문에도 인용된 서식 청크의 내려받기 + 근거에 나오는 고정 링크 + 인용 문서의 담당 연락처. URL·전화는 LLM이 아니라 청크 메타데이터·`actions.py`·`contacts.json`에서만. 날짜를 물었는데 답에 날짜가 없으면 안내 한 줄, 인용 서식에 Port-MIS 안내가 있는데 본문에 없으면 한 줄 덧붙인다. unknown이면 출처를 비운다 | `rag_real.py:build_actions`, `missing_date`, `online_port_mis_ref`, `localize` | — | [19](../handoff/19_unknown_threshold.md), [31](../handoff/31_answer_gate.md) |
| ⑮ | SSE로 `token`(답 조각) → `sources`(근거, 순서 = [n]) → `done`(로그 id, 답 종류, 버튼, 선택지). 실패하면 `error`. 로그 테이블엔 질문·답·근거·답 종류·오류·단계별 시간(`timings`)을 남긴다. 읽기·구절 기록(`trace`)은 로그 테이블에 저장하지 않고 측정 스크립트 결과에만 남는다 | `app/main.py:chat`, `rag_real.py:timed` | — | — |

**파일 지도** (`src/api/app/`, 읽는 순서 추천)

| 파일 | 한 줄 |
|---|---|
| [rag_real.py](../../src/api/app/rag_real.py) | 전체 조립. `answer()` 안의 `tokens()`가 위 순서도 그대로다. **여기부터 읽는다** |
| [search.py](../../src/api/app/search.py) | 벡터 검색 SQL, 상한·제외 규칙 |
| [rerank.py](../../src/api/app/rerank.py) | 재정렬 |
| [gate.py](../../src/api/app/gate.py) | 관문(답변 전 판정)과 `hold` |
| [prompt.py](../../src/api/app/prompt.py) | 지시문, 근거 글, 정리 줄, 화면 거르기 |
| [quotes.py](../../src/api/app/quotes.py) | 구절 대조 |
| [reader.py](../../src/api/app/reader.py) · [picker.py](../../src/api/app/picker.py) | 넓게 읽기 · 줄 고르기 (둘 다 기본 꺼짐) |
| [gpu.py](../../src/api/app/gpu.py) · [lang.py](../../src/api/app/lang.py) · [main.py](../../src/api/app/main.py) | GPU 서버 호출 · 언어 판별 · API 입구(SSE) |
| [faq_answers.py](../../src/api/faq_answers.py) · [try_real.py](../../src/api/try_real.py) · [eval_dev.py](../../src/api/eval_dev.py) | 구성별 답 모으기 · 질문 하나 시험 · 개발 묶음 측정 |

**인용 번호 [n]의 뜻:** `sources`의 순서가 곧 번호다. 구절 대조를 켜면 남은 번호만 1부터 다시 매기고, `sources`도 그 순서로 줄인다. 서식 버튼 번호도 새 번호로 바꾼다(`rag_real.py`의 `mapping`).

### 1.3 답 종류

| 종류 | 언제 | 화면 |
|---|---|---|
| `answer` | 근거로 답함 | 본문 + 출처 + 버튼 |
| `clarify` | 질문 대상이 여럿이라 되물음(지시문 6번). 선택지 2~4개 | 질문 한 문장 + 선택지 |
| `unknown` | ⑤ 문턱 / ⑩ 관문 "없음" / ⑫ 확인 불가 문구 / ⑬ 구절 대조로 남는 줄 없음 | 고정 문구 + 대표전화. 출처 없음 |
| `error` | 처리 중 예외 (로그에만 이 값) | `error` 이벤트 |

---

## 2. 스위치

### 2.1 환경 스위치

코드에서 `os.getenv`로 읽는 값이다. **값은 여기 적지 않는다.** 서비스(Render)에 실제로 무엇이 켜져 있는지는 이 문서로 알 수 없다.
참고로 [31](../handoff/31_answer_gate.md)에는 2026-10-14에 Render에서 `RAG_GATE=on`, `RAG_RERANK=on`으로 배포했다는 기록이 있다.

| 스위치 | 기본값 | 켜면(바꾸면) 달라지는 것 | 위치 | 추가 기록 |
|---|---|---|---|---|
| `RAG_MODE` | `mock` | `real`이면 실제 파이프라인. 아니면 가짜 답 | `rag.py` | [src/api/README](../../src/api/README.md) |
| `UNKNOWN_THRESHOLD` | `0.48` | ⑤ 문턱 | `rag_real.py` | [19](../handoff/19_unknown_threshold.md) |
| `RAG_K` | `5` | 근거 개수 | `rag_real.py` | — |
| `RAG_MAX_LAW` / `RAG_MAX_FORM` | `2` / `1` | 법령 조문 / 법령 서식 상한 | `search.py` | [22](../handoff/22_laws.md), [30](../handoff/30_r10_pass_forms.md) |
| `RAG_RERANK` | `off` | ⑥ 재정렬 | `rerank.py` | [28](../handoff/28_rerank.md) |
| `RAG_RERANK_N` / `RAG_RERANK_TRUNCATE` | `15` / `1024` | 재정렬할 후보 수 / 토큰 상한 | `rerank.py` | [33](../handoff/33_site_expansion.md), [31](../handoff/31_answer_gate.md) |
| `RAG_GATE` | `off` | ⑩ 관문 | `gate.py` | [31](../handoff/31_answer_gate.md) |
| `RAG_GATE_MODEL` | `gate-llm` | 판정 모델 이름 | `gate.py` | [31](../handoff/31_answer_gate.md) |
| `RAG_GATE_CHARS` | `0`(답변과 같음) | 판정에 넘기는 근거당 글자 수(실험용) | `gate.py` | [31](../handoff/31_answer_gate.md) |
| `RAG_GATE_RULE` | `off` | `strict`면 "주제"가 아니라 "그 대상의 그 항목"을 다루는지 판정 | `gate.py` | 인수인계 문서 없음. 커밋 `05290a9`, [evaluation_metrics 6절](../contracts/evaluation_metrics.md) |
| `RAG_READ` / `RAG_READ_CHARS` | `chunk` / `4500` | `doc`이면 ⑦ 읽기 넓히기 | `reader.py` | [38](../handoff/38_read_quote.md) |
| `RAG_QUOTE` | `off` | ⑬ 구절 대조. 지시문에 구절 적기가 붙고, 답을 모았다가 한 번에 낸다 | `prompt.py`, `quotes.py` | [38](../handoff/38_read_quote.md) |
| `RAG_SCOPE_RULE` | `off` | 조건·범위 지키기 지시를 덧붙임 (효과 없음) | `prompt.py` | [39](../handoff/39_dev_judge.md), [40](../handoff/40_hallucination_hypotheses.md) |
| `RAG_SELECT` (+`_MODEL`, `_PAD`=1) | `off` | 답 전에 근거 줄을 번호로 고르고 고른 줄만 보여 줌 (효과 없음) | `picker.py` | [39](../handoff/39_dev_judge.md), [40](../handoff/40_hallucination_hypotheses.md) |
| `RAG_LAW_NOTE` | `off` | 법령 근거에 "일반 정의·기준" 표시 (측정 전) | `prompt.py` | [37](../handoff/37_law_note_def_scope.md) |
| `RAG_DEF_SCOPE` | `off` | ④-3 정의 조문 빼기 (측정 전) | `search.py` | [37](../handoff/37_law_note_def_scope.md) |
| `RAG_CHUNK_CHARS` / `RAG_TEMPERATURE` | `3000` / `0.1` | 근거당 글자 상한 / 생성 온도 | `prompt.py`, `rag_real.py` | — |
| `INDEX_VERSION`, `DATABASE_URL`, `GPU_URL`, `GPU_API_KEY` | 없음(`DATABASE_URL`만 코드에 로컬 기본값이 있음) | 색인 이름, DB 주소, GPU 서버 주소·키. **비밀값이라 저장소·채팅에 올리지 않는다** | `search.py`, `db.py`, `gpu.py` | [src/api/README](../../src/api/README.md) |

켜는 값 판정: 대부분 `on`·`1`·`true`(대소문자 무관)면 켜짐이다. 예외는 셋이다: `RAG_READ`는 글자 그대로 `doc`, `RAG_GATE_RULE`은 `strict`, `RAG_MODE`는 `real`일 때 켜진다.

### 2.2 측정 구성 (`faq_answers.py`의 `VERSIONS`)

모든 읽기·구절 구성의 공통값 `BASE` = `RAG_RERANK=on`, `RAG_GATE=on`, `RAG_LAW_NOTE=off`, `RAG_DEF_SCOPE=off`.

| 구성 | 켜는 스위치 | 쓰임 |
|---|---|---|
| `v1` | `RAG_MAX_LAW=0`, `RAG_MAX_FORM=0`, 재정렬·관문 끔 | 홈페이지 청크만 (팀 V1) |
| `v2` | 재정렬·관문 켬 | 그때 실서비스 (팀 V2) |
| `base` | BASE + `RAG_READ=chunk`, `RAG_QUOTE=off` | 기준 |
| `read` | BASE + `RAG_READ=doc` | 넓게 읽기 |
| `quote` | BASE + `RAG_QUOTE=on` | 구절 대조 |
| `readquote` | BASE + `RAG_READ=doc`, `RAG_QUOTE=on` | 둘 다 |
| `base_nogate` | base에서 `RAG_GATE=off` | 관문 영향 보기 |
| `select` | base + `RAG_SELECT=on` | 가설 4 |
| `base_gs` | base + `RAG_GATE_RULE=strict` | 관문 대상·항목 지시문 |
| **`quote_gs`** | quote + `RAG_GATE_RULE=strict` | **잠정 채택** ([evaluation_metrics 6절 6번](../contracts/evaluation_metrics.md)) |

---

## 3. 구절 대조와 관문, 쉬운 말로

### 3.1 관문 (답변 전 판정)

**무엇을 막나.** 점수 문턱(0.48)은 넘었는데 근거에 답이 없는 질문이다. 이때 Qwen은 비슷해 보이는 근거를 붙잡고 답하거나 엉뚱하게 되묻는다. 예: "해상 운임"을 물었는데 "어느 시설의 사용료인가요?"라고 되물음. 재정렬만 켰을 때 이 문제가 커져서 관문을 만들었다([28](../handoff/28_rerank.md), [31](../handoff/31_answer_gate.md)).

**어떻게.**
- 입력: 지시문 + `[근거]`(⑦까지 거친 근거) + `[질문]` → 판정 모델(GPU 0번의 Qwen3-14B, 이름 `gate-llm`).
- 출력: "있음" 또는 "없음" 한 단어. 응답에 "없음"이 들어 있으면 막는다.
- 생성과 동시에 시작한다. 판정이 나올 때까지 생성 조각은 모아 둔다(`hold`). 있음이면 모은 조각부터 흘려보낸다.
- `strict`(`RAG_GATE_RULE`)는 "주제를 다루나" 대신 "질문이 묻는 **대상**(어느 단지·부지·기업)의 **항목**(면적·금액·기한 등)을 다루나"를 묻는다. 배후단지 평가 개발 반에서 "주제는 같고 대상·항목이 다른" 답이 걸러지지 않아 넣었다(`gate.py` 주석).

**실패하면 (fail open).** 판정 모델 오류, 8초 초과, 응답이 "있음"도 "없음"도 아니면 **판정 없이 답한다**(`answerable`이 `True`). 로그에 경고만 남는다. 관문 때문에 답이 막히지 않게 한 것이다.
운영 주의: 판정 모델만 꺼지고 재정렬이 살아 있으면 "확인 불가 대신 답하기"가 다시 나올 수 있다. GPU 서버 중계 프로그램(`gateway.py`)의 `/health`에서 `gate`를 본다. API 서버의 `/health`가 아니다([31](../handoff/31_answer_gate.md) 끝).

**대가.**
- 판정 정확도(141문항): 14B는 답이 있는데 잘못 막음 0, 확인 불가를 맞게 막음 7(물동량 질문 하나 놓침). 판정 시간 중앙 0.64초([31](../handoff/31_answer_gate.md)).
- 첫 글자 시간: 끔 중앙 1.99초 → 판정+재정렬 2.14초(같은 문서, 1회 측정).
- FAQ 75문항에서 `base_nogate`는 답변/되묻기/확인 불가 61/3/11로 기준과 같았다([38](../handoff/38_read_quote.md)).
- `strict`는 배후단지 보류 반에서 거부해야 할 9문항 중 2문항을 못 막았다(기준+관문 구성, [evaluation_metrics 5절](../contracts/evaluation_metrics.md)).

### 3.2 구절 대조

**무엇을 막나.** 답이 [2]라고 번호를 달았는데 [2]에 그런 내용이 없는 경우, 곧 "지어낸 인용"이다. 팀 GG 답변 엔진의 방식을 Qwen3-32B에 옮겨 온 것이다([설계](../planning/read_quote_design_20261129.md) 1절).

**어떻게.**
1. 지시문에 한 가지를 더한다: 본문에 쓴 근거 번호마다 그 근거에서 **글자 그대로 복사한 구절(15~50자)**을 정리 줄 `quotes`에 적어라.
2. 답이 끝나면 코드가 구절마다 근거 글에서 찾는다(`locate`).
   - **글자 그대로**(`quote_exact`): 띄어쓰기·따옴표·가운뎃점 차이는 무시. "…"로 줄였으면 조각이 순서대로 300자 안에 있어야 한다.
   - **거의 그대로**(`quote_near`): 끝 어미, 조사 하나, 낱말 단위로 건너뛴 60자 이하만 차이로 인정한다. 건너뛴 글에 숫자·부정 표현·조건 말·나열 경계가 있으면 탈락("200만원"→"200원", "안 된다"→"한다" 같은 것을 막는다).
   - 8자 미만 구절은 치지 않는다(`MIN_QUOTE=8`).
3. 구절이 다른 근거에 있으면 본문의 번호를 그 근거로 옮긴다(`move_citations`). 확인 안 된 번호는 `[0]`이 되어 빠진다.
4. 확인된 번호가 하나도 없는 줄·문장, 번호 없는 줄을 뺀다(`filter_lines`). "다음과 같습니다."처럼 목록을 여는 짧은 줄은 목록이 남으면 살린다.
5. 남은 번호를 1부터 다시 매긴다(`renumber`). 출처도 남은 것만.

- 입력: 모은 답 본문 + 정리 줄의 `quotes` + 근거(`reads`). 출력: 걸러진 본문, 새 번호표, 기록(`trace["quotes"]`).
- 되묻기·확인 불가 답은 구절 없이 통과한다.

**실패하면.**
- 정리 줄을 못 읽음(없음·깨짐·잘림) → **대조 없이 그대로 내보낸다**(`format_fail`, 경고 로그).
- 정리 줄은 읽었는데 남는 줄이 없음 → **unknown**(관문이 막았을 때와 같게).

**대가.**
- 답을 다 모았다가 대조 뒤 한 번에 내보내므로 **첫 출력 = 전체 응답 시간**이다.
- FAQ 75문항(`base` → `quote`): 환각률(인용 판정) 28.0% → 18.7%, 인용 정확도 62.3% → 70.6%. 대신 답변 61 → 51, 확인 불가 11 → 24, 평균 첫 출력 2.71초 → 7.19초. 지지되고 환각 없는 답변은 38 → 36으로 늘지 않았다([38](../handoff/38_read_quote.md)).
- 배후단지 보류 반(`quote_gs`): 인용 정확도 73.1%, 환각률(세트 정의) 7.5%. 답해야 하는데 안 한 문항 5/31(받은 버전 1/31), 첫 출력 4.36초(받은 버전 1.45초)([evaluation_metrics 5·6절](../contracts/evaluation_metrics.md)).
- Qwen은 구절의 약 30%를 글자 그대로 옮기지 못한다. 표에서 온 답(요금표·수심표)은 옮길 구절이 없어 막히기 쉽다([38](../handoff/38_read_quote.md)).
- 구절은 "그 근거에 이 글이 있다"만 본다. **답 문장이 그 구절과 같은 뜻인지는 보지 않는다.** 그래서 "조건을 뺀 답"은 못 잡는다([39](../handoff/39_dev_judge.md)).

---

## 4. 개선 실험의 흐름

| 가설 | 결과 | 문서 |
|---|---|---|
| 재정렬로 1위 정답을 늘리면 답이 좋아진다 | 1위 정답은 늘었지만(3회 반복 15/39 → 30/39) 확인 불가여야 할 질문이 6/6 → 2/6으로 흔들림. 단독으로는 끔 | [28](../handoff/28_rerank.md) |
| 관문을 붙이면 재정렬을 켜도 된다 | 흔들림 해결(u02·u04 3/3 확인 불가). 다른 GPU의 14B로 동시 판정해 첫 글자 지연을 줄임. 10/14 서비스에 켬 | [31](../handoff/31_answer_gate.md) |
| 긴 법령 조문을 항 단위로도 색인하면 한 항만 묻는 질문이 잡힌다 | 효과는 작고 나빠진 것 없음. 법령만 적용 | [32](../handoff/32_small_to_big.md) |
| 법령 근거 표시·정의 조문 빼기 | 구현만, GPU 측정 전. 검색만 보면 정의 조문 빼기는 효과 거의 없음 | [37](../handoff/37_law_note_def_scope.md) |
| 문서를 넓게 읽히면 인용·환각이 나아진다 | FAQ에서 기준과 차이 없음(환각률(인용 판정) 28.0% → 26.7%). 4,500자 예산에선 더 읽히는 양이 적음 | [38](../handoff/38_read_quote.md) |
| 구절 대조로 지어낸 인용을 막는다 | FAQ 환각률(인용 판정) 28.0% → 18.7%. 다만 답을 덜 해서 준 몫이 크다. 문항별로 견준 검정에서 p≈0.17(우연일 가능성을 배제 못 함) | [38](../handoff/38_read_quote.md) |
| (가설 0) FAQ 없이 개발 묶음으로 환각을 잰다 | 도구 완성. 같은 구성을 두 번 재도 139문항 중 15문항 판정이 뒤집힘 → 한 번 측정의 흔들림 크기를 앎 | [39](../handoff/39_dev_judge.md), [40](../handoff/40_hallucination_hypotheses.md) |
| (가설 1) 관문 물음을 대상 확인으로 | 그때는 시험 안 함(겨누는 유형이 27건 중 5건). 비슷한 생각이 뒤에 `RAG_GATE_RULE=strict`로 배후단지에서 시험됨 | [40](../handoff/40_hallucination_hypotheses.md) 8절, [evaluation_metrics](../contracts/evaluation_metrics.md) |
| (가설 2) "조건·범위를 지켜라" 지시 | 효과 없음(개발 묶음 환각 답 수(인용 판정) 30 → 29, 사라짐 19 · 새로 생김 18). 답 11% 길어짐 | [40](../handoff/40_hallucination_hypotheses.md) 4절 |
| (가설 3) 답을 쓴 뒤 문장마다 검증 | 넣기 전 탈락. 14B는 깨끗한 답의 25%를 잘못 잡고, 32B는 환각의 11%만 잡음 | [40](../handoff/40_hallucination_hypotheses.md) 5절 |
| (가설 4) 답 전에 근거 줄을 골라 줌 | 효과 없음(개발 묶음 환각 답 수(인용 판정) 30 → 26, p=0.59). 평균 +0.55초. FAQ도 21 → 19 | [40](../handoff/40_hallucination_hypotheses.md) 6절 |
| 구절 대조 + strict 관문 (`quote_gs`) | 배후단지 보류 반에서 목표 두 지표에 가장 가까움 → 잠정 채택. 받은 버전과의 차이는 통계로 확인 안 됨(p=0.125) | [evaluation_metrics 6절](../contracts/evaluation_metrics.md) |

**종합 판단(동욱, [40](../handoff/40_hallucination_hypotheses.md) 7절):** 환각은 Qwen3-32B가 답을 쓰는 단계에서 생긴다(조건을 떼고 대상을 바꿈). 지시·근거 줄이기·같은 급 모델의 검증으로는 줄지 않았다. 줄어드는 방향이 보인 건 "답을 덜 하는" 방법뿐이었다. 더 센 답변 모델이나 검증 모델이 필요하다.

---

## 5. 알려진 한계와 주의점

**동작 쪽**
- 구절 대조를 켜면 글자가 흘러나오지 않고 한 번에 나온다. 관문만 켜도 판정이 나올 때까지는 조각을 붙잡는다.
- 구절 대조는 "…"로 줄인 구절 안에서 뜻을 바꾼 것, 띄어쓰기로만 구별되는 조건("동반 시")을 뺀 구절을 못 거를 수 있다([38](../handoff/38_read_quote.md) 남은 위험).
- 관문은 fail open이다. 판정 모델이 꺼져도 답은 계속 나가지만 그만큼 거르지 못한다.
- 관문을 통과한 다른 항만 질문 사례가 있다("부산항 운영사 알려줘", [31](../handoff/31_answer_gate.md)). 코드의 `other_port_only`는 정해진 항만 이름 + "항·항만·터미널·부두" 꼴만 잡는다.
- 점수 문턱 0.48은 2026-10-02 옛 색인에서 정한 값이다([19](../handoff/19_unknown_threshold.md)). 색인이 바뀐 뒤 다시 쟀는지는 확인 필요.
- `trace`(읽기·구절 기록)는 서비스 로그 테이블에 남지 않는다. 측정 스크립트 결과에만 있다.
- GPU 서버는 공유 서버이고, 임시 터널 주소가 켤 때마다 바뀐다([GPU 서버 README](../../infra/gpu_server/README.md)).

**측정 쪽**
- 판정은 사람이 아니라 Claude가 했다. "조건 누락을 환각으로 볼지"에서 판정자가 가장 갈린다([40](../handoff/40_hallucination_hypotheses.md) 9절).
- 가설마다 한 번씩 쟀다. "효과 없음"은 "한 번 측정으로 구별되는 효과가 없음"이라는 뜻이다.
- 개발 묶음 숫자는 FAQ보다 낙관적이다(지시문을 그 묶음으로 맞춤).
- 배후단지 128청크 DB에서는 Hit@5가 천장(100%)에 붙어 검색 방식 차이를 못 가른다([evaluation_metrics 5절](../contracts/evaluation_metrics.md)).
- 개발 반의 개선이 보류 반으로 옮겨 가지 않았다(기준+관문 세트 환각: 개발 반 어림 7.5%, 보류 반 20.0%).

**아직 안 한 것**
- `quote_gs`는 서비스에 적용하지 않았다. 코드 기본값은 꺼진 그대로다. 적용하려면 환경값을 켜고 고친 DB를 올려야 한다.
- 128청크 배후단지 DB와 카테고리 DB 파일은 Git에 없다. 필요하면 동욱에게 파일로 받는다([04 문서](04_db_and_v3_results.md) 2절).
- "이용자가 카테고리를 고르고 그 카테고리 DB만 검색"하는 기능은 `src/api` 코드에 아직 없다. 측정은 실행 안에서 검색 대상만 그 카테고리 DB로 바꿔서 했다([04 문서](04_db_and_v3_results.md) 6절).

---

## 6. 직접 돌려 보기

아래는 저장소 문서에 적힌 명령만 옮긴 것이다. 환경값은 저장소 루트 `.env`(Git 제외)에 넣는다. 필요한 이름: `DATABASE_URL`, `GPU_URL`, `GPU_API_KEY`, `INDEX_VERSION`. **값을 채팅·문서에 붙이지 않는다.**

```bash
# 백엔드 개발 서버 (src/api/README.md). RAG_MODE가 없으면 가짜 답
cd src/api
uv sync
uv run fastapi dev app/main.py          # http://localhost:8000/docs

# 실제 모드로 질문 하나 (src/api/try_real.py, 로그를 남기지 않음)
uv run python try_real.py "질문"

# 단위 테스트 (가짜 GPU·검색, src/api에서)
uv run python test_rag_real.py
uv run python test_quotes.py
uv run python test_reader.py

# 개발 묶음 측정 (src/api/eval_dev.py)
uv run python eval_dev.py --label 이름

# 구성별 답 모으기 (src/api/faq_answers.py, evaluation_metrics 2절)
uv run python faq_answers.py --version quote_gs --index <색인> --dir ../../evaluation/private/<세트>
```

- 스위치는 셸에서 앞에 붙여 켠다(예: [37](../handoff/37_law_note_def_scope.md)의 `RAG_LAW_NOTE=on uv run python eval_dev.py ...`). `faq_answers.py`는 `--version`이 스위치를 대신 정한다.
- 실제 모드는 GPU 서버(임베딩·재정렬·판정·생성)가 켜져 있어야 한다. 켜는 법은 [GPU 서버 README](../../infra/gpu_server/README.md)의 `start_qwen.sh`, `start_bge.sh`, `start_reranker.sh`, `start_gate.sh`, `start_gateway.sh`, `start_tunnel.sh`.
- `evaluation/private/`는 FAQ·평가 문항이 있는 비공개 폴더다. 결과를 보고 지시문을 고치지 않는다([evaluation_boundary](../contracts/evaluation_boundary.md)).

---

## 7. 용어 풀이

| 용어 | 뜻 |
|---|---|
| 청크 / 부모·자식 청크 | 문서를 자른 조각. 긴 법령 조문(부모)은 항 단위 조각(자식)도 따로 색인한다. 검색은 자식으로 걸려도 답변 모델엔 부모 전체를 준다 |
| 색인 (`INDEX_VERSION`) | 청크 + 벡터를 Neon에 넣은 한 벌. 이름은 `bge-m3-dense-<해시>` |
| 임베딩 | 글을 숫자 벡터로. 질문과 청크가 가까우면 점수(코사인 유사도)가 높다 |
| 재정렬 | 질문과 청크를 한 쌍으로 읽고 관련도를 다시 매기는 모델. 벡터보다 정확하지만 느리다 |
| 확인 불가 (`unknown`) | "확인한 공식 자료만으로는 답을 확정하기 어렵습니다" + 대표전화 |
| 받은 버전 | 11월 넷째 주에 갈라서 만든 세 갈래 중 배후단지로 범위를 좁힌 버전. 동욱 버전과는 다른 갈래다([04 문서](04_db_and_v3_results.md) 1절) |
| 관문 (gate) | 이 문서에선 **답변 전 판정**(`gate.py`). 주의: GPU 서버의 `gateway.py`도 코드 주석에서 "관문"이라 부른다. 둘은 다른 것이다 |
| fail open | 검사 장치가 고장 나면 막지 않고 통과시키는 것 |
| 구절 대조 | 답이 적은 원문 구절을 코드가 근거 글과 맞춰 보는 것 |
| 정리 줄 (`@@META`) | 답 끝에 모델이 쓰는 JSON 한 줄. 답 종류·선택지·버튼·서식·구절. 화면엔 안 보인다 |
| 환각 | 근거와 어긋나는 내용. 정의는 [02](02_metrics.md) |
| 개발 묶음 / FAQ / 보류 반 | 고칠 때 보는 질문 / 마지막에 한 번만 재는 질문 / 배후단지 세트 중 개발 중에 보지 않은 40문항 |
| SSE | 서버가 조각을 차례로 밀어 보내는 방식. 화면은 `token`을 받아 글자를 늘린다 |

## 8. 스스로 점검 질문

1. 질문이 들어와서 LLM을 **한 번도 부르지 않고** 끝나는 경우 세 가지는? (힌트: ③, ⑤, 다른 항만)
2. 확인 불가 문턱은 재정렬 점수와 벡터 점수 중 무엇으로 보나? 왜 그렇게 했을까? (`rerank.py` 머리 주석)
3. "Port-MIS가 뭐예요?"는 점수가 낮은데도 왜 바로 unknown이 되지 않나?
4. 문서당 상한과 법령 상한이 없으면 어떤 일이 생겼나? 법령 서식은 왜 법령 상한에서 따로 셀까?
5. 관문이 생성과 **동시에** 도는데, 사용자는 "없음"으로 막힌 답의 앞부분을 볼 수 있나? 왜?
6. 판정 모델이 꺼져 있으면 어떻게 되나? 그게 왜 위험할 수 있나?
7. 구절 대조로 답이 통째로 unknown이 되는 경우와, 대조 없이 그대로 나가는 경우를 구별해 설명해 보라.
8. 구절 대조가 "조건·범위를 뺀 답"을 못 잡는 까닭은?
9. 구절 대조를 켜면 환각률이 줄었는데 "지지되고 환각 없는 답변" 수는 왜 늘지 않았나?
10. `quote_gs`를 고른 이유와 치른 대가를 각각 두 가지씩 말해 보라.
