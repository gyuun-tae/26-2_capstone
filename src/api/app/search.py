"""Neon pgvector 검색 (색인은 scripts/18_load_pgvector.py로 넣는다).

결과 형식은 제안서 1절: {"chunk": 청크 그대로, "score": 코사인 유사도}. 쓸 색인 버전은 INDEX_VERSION으로 명시한다.
한 문서의 청크가 상위를 다 차지하지 않게 문서당 MAX_PER_DOC개까지만 남긴다 (예: "예약"에 체육시설 표 5개만 나와
홍보관·항만안내선이 빠지면 LLM이 되물을 수 없다).
법령·고시(doc_id LAW-…)는 k개 중 MAX_LAW개까지만 넣는다. 조문 수가 많아 YGPA 안내(Port-MIS·서식·연락처)를 밀어내기
때문 (예: "입항 신고는 어디서" → 근거 5개가 모두 법령이 되어 Port-MIS 안내가 빠짐, docs/handoff/22_laws.md).
법령 서식(chunk_kind whole_form, scripts/27)은 이 상한에 세지 않는다: 내려받을 서식이라 조문처럼 안내를 밀어내지 않고,
세면 "출입 신고서 어디서 받아요?"에 서식이 조문 2개에 밀려 빠진다. 대신 법령 서식끼리 MAX_FORM개 상한을 따로 둔다:
상한이 없으면 "신고서"가 들어간 다른 법령 서식이 남는 자리를 채워 LLM이 함께 소개한다
(예: "출입 신고서는 어디서" → 자유무역지역법 "사업개시 신고서", 평가 w01).
적용 대상이 한정된 문서(SCOPED_DOCS)는 질문에 그 대상을 가리키는 말이 있을 때만 후보에 넣는다. 예: 통과선박 지침은
"입항 절차"에도 1위로 올라와 LLM이 통과선박 절차를 일반 입항 절차처럼 답했다(팀원 로그 39·46·47·69, 지시문으로는 흔들림).
반대로 선박 '출입 신고'를 물으면 사람·차량 출입증 서식(PASS_FORMS)을 뺀다. "출입"·"신청서"가 겹쳐 1·2위로 올라와
LLM이 출입 신고서의 관련 서식이라고 소개했다(로그 125, 평가 r10). 출입증을 허용 조건으로 거는 쪽은 "출입즘"(오타)·
"드나드는 업체"·영어 질문을 놓쳐서 쓰지 않는다.
문서당·법령 상한은 DB 안에서 적용하고 고른 k개의 청크 원문만 가져온다 (후보 원문을 모두 받으면 느리다).
"""
import os
import re

from sqlalchemy import text

from app import lang
from app.db import engine

MAX_PER_DOC = 2
MAX_LAW = 2
MAX_FORM = 1
# 문서 → 질문에 이 말 중 하나가 있어야 검색 후보가 되는 문서 (대상이 한정된 지침·서식)
SCOPED_DOCS = {
    "YGPA-028": ("통과",),  # 통과선박 인정 신청서
    "YGPA-030": ("통과",),  # 여수항ㆍ광양항 통과선박 운영 지침
}

# 거리 → 자식 청크(항 단위, src/rag/parts.py)는 부모 조문으로 합침(unit, 가장 가까운 거리) → 문서별 순위(rn) → 문서당 상한
# → 종류별 순위(rg) → 법령 조문·법령 서식 상한 → 상위 k개만 부모 청크 원문과 합친다. 자식이 걸렸으면 그 항(part)도 돌려준다.
# 종류(kind): law = 법령 조문·별표, form = 법령 서식, other = 그 밖. 청크 수천 개라 전체 비교
SQL = text("""
SELECT c.chunk, 1 - r.dist AS score, r.part
FROM (
    SELECT unit, dist, kind, part, row_number() OVER (PARTITION BY kind ORDER BY dist, unit) AS rg
    FROM (
        SELECT unit, dist, kind, part, row_number() OVER (PARTITION BY doc_id ORDER BY dist, unit) AS rn
        FROM (
            SELECT DISTINCT ON (unit) unit, doc_id, dist, kind, part
            FROM (SELECT COALESCE(chunk->>'parent_chunk_id', chunk_id) AS unit, doc_id,
                         embedding <=> CAST(:q AS vector) AS dist,
                         CASE WHEN doc_id NOT LIKE 'LAW-%' THEN 'other'
                              WHEN chunk->>'chunk_kind' = 'whole_form' THEN 'form' ELSE 'law' END AS kind,
                         CASE WHEN chunk->>'parent_chunk_id' IS NOT NULL THEN chunk->>'text' END AS part
                  FROM rag_chunks WHERE index_version = :version AND NOT (doc_id = ANY(:excluded))
                    AND COALESCE(chunk->>'language', 'ko') = ANY(:langs)
                    AND NOT (:skip_def AND doc_id LIKE 'LAW-%' AND chunk->>'text' ~ '^제[0-9]+조(의[0-9]+)?[(]정의[)]')) d
            ORDER BY unit, dist
        ) u
    ) p
    WHERE rn <= :per_doc
) r
JOIN rag_chunks c ON c.index_version = :version AND c.chunk_id = r.unit
WHERE r.kind = 'other' OR (r.kind = 'law' AND r.rg <= :max_law) OR (r.kind = 'form' AND r.rg <= :max_form)
ORDER BY r.dist, r.unit
LIMIT :k
""")



def law_cap() -> int:
    return int(os.getenv("RAG_MAX_LAW", MAX_LAW))  # 실험용 조정값


def form_cap() -> int:
    return int(os.getenv("RAG_MAX_FORM", MAX_FORM))


def kind(chunk: dict) -> str:
    """상한을 따로 세는 묶음 (SQL의 kind와 같은 규칙): law = 법령·고시 조문·별표, form = 법령 서식, other"""
    if not chunk["doc_id"].startswith("LAW-"):
        return "other"
    return "form" if chunk.get("chunk_kind") == "whole_form" else "law"


def is_capped_law(chunk: dict) -> bool:
    """법령 상한에 세는 청크: 법령·고시 조문·별표. 법령 서식은 세지 않는다"""
    return kind(chunk) == "law"


PASS_FORMS = ("YGPA-022", "YGPA-023", "YGPA-024", "YGPA-025")  # 출입증 분실경위서·출입업체 등록·기간연장·발급 신청서
VESSEL_REPORT = re.compile(r"출입\s*신고")


def is_foreign(question: str) -> bool:
    """한글이 없는 질문이면 영·일·중 안내 페이지도 후보로. 한국어 질문에는 외국어 청크를 넣지 않는다 (같은 내용의 번역본이 자리만 차지)"""
    # 판별은 app/lang.py — 한글이 섞인 영어 질문("How do I get a 출입증?")도 외국어
    return bool(question.strip()) and not lang.is_korean(question)


def chunk_languages(question: str) -> list[str]:
    """검색 후보로 받을 청크 언어: 한국어 + 질문 언어. 영어 질문에 일·중 페이지가 자리를 차지했다
    (2026-11-09, 이미지 글이 들어간 일·중 Port-MIS 흐름도가 영어 출입증 질문 t24의 상위를 채움).
    가나 없이 한자만 쓴 질문은 일·중을 가를 수 없어 둘 다 받는다"""
    if not is_foreign(question):
        return ["ko"]
    found = lang.detect(question)
    return ["ko", "zh", "ja"] if found == "zh" else ["ko", found] if found in ("en", "ja") else ["ko", "en", "ja", "zh"]


# 법령 '제n조(정의)' 조문 (자식인 항 단위 청크도 같은 머리로 시작한다). SQL의 조건과 같은 규칙
DEFINITION_ARTICLE = re.compile(r"제[0-9]+조(의[0-9]+)?[(]정의[)]")
# 뜻을 묻는 말. "뭐가 있어요"·"몇 명"처럼 현황을 묻는 말은 넣지 않는다. 애매하면 뜻을 묻는 것으로 본다(= 지금까지처럼 정의 조문 포함)
ASKS_DEFINITION = re.compile(
    r"뜻|의미|정의|란\s|란\?|무엇(인가요|입니까|인지|이에요|예요|이죠|일까|이냐|을\s*말)|뭐\s*(예요|에요|야|임|죠|지|냐|니|인가요|인지|하는|를\s*말)"
    r"|뭔(가요|지|데)|무슨\s*(뜻|말)|말하(나요|는|죠)|말합니까|가리키")


def is_definition(chunk: dict) -> bool:
    """법령·고시의 정의 조문인가 (YGPA 규정의 정의 조문은 대상이 아님)"""
    return chunk["doc_id"].startswith("LAW-") and bool(DEFINITION_ARTICLE.match(chunk["text"]))


def asks_definition(question: str) -> bool:
    return bool(ASKS_DEFINITION.search(question))


def skip_definitions(question: str) -> bool:
    """정의 조문 범위 (RAG_DEF_SCOPE, 측정 전이라 기본 off — docs/handoff/37_law_note_def_scope.md):
    뜻을 묻지 않는 한국어 질문이면 법령 정의 조문을 검색 후보에서 뺀다. 정의 조문은 용어가 많이 나와 현황을 묻는 질문
    ("…에는 어떤 시설이 있나요")에도 겉모습이 비슷해 올라오고, LLM이 법령의 일반 정의를 이 항만의 현황처럼 답할 수 있다.
    외국어 질문은 뜻을 묻는지 판단하지 않고 그대로 둔다"""
    if os.getenv("RAG_DEF_SCOPE", "off").lower() not in ("on", "1", "true"):
        return False
    return bool(question.strip()) and lang.is_korean(question) and not asks_definition(question)


def excluded_docs(question: str) -> list[str]:
    excluded = [doc for doc, words in SCOPED_DOCS.items() if not any(w in question for w in words)]
    if VESSEL_REPORT.search(question) and "출입증" not in question:
        excluded += PASS_FORMS
    return excluded


def search(query_vector: list[float], k: int = 5, question: str = "", max_law: int | None = None) -> list[dict]:
    """max_law: 법령 조문·서식 상한을 바꿀 때 (재정렬 후보는 상한 없이 받고 재정렬 뒤에 상한을 건다, app/rerank.py)"""
    version = os.getenv("INDEX_VERSION")
    if not version:
        raise RuntimeError("INDEX_VERSION이 설정되지 않았습니다")
    q = "[" + ",".join(map(str, query_vector)) + "]"
    with engine.connect() as conn:
        max_form = form_cap() if max_law is None else max_law
        if max_law is None:
            max_law = law_cap()
        rows = conn.execute(SQL, {"q": q, "version": version, "per_doc": MAX_PER_DOC, "max_law": max_law,
                                  "max_form": max_form, "k": k, "excluded": excluded_docs(question),
                                  "langs": chunk_languages(question), "skip_def": skip_definitions(question)}).all()
    # part: 자식(항)이 걸렸을 때 그 항 글 — 재정렬은 부모 전체 대신 이것을 읽는다 (app/rerank.py)
    return [{"chunk": chunk, "score": float(score)} | ({"part": part} if part else {}) for chunk, score, part in rows]


DOC_CHUNKS_SQL = text("""
SELECT doc_id, chunk FROM rag_chunks
WHERE index_version = :version AND doc_id = ANY(:ids) AND chunk->>'parent_chunk_id' IS NULL
  AND COALESCE(chunk->>'language', 'ko') = ANY(:langs)
""")


def doc_chunks(doc_ids: list[str], question: str = "") -> dict[str, list[dict]]:
    """문서별 부모 청크 전부 (항 단위 자식 제외, 질문 언어 제한). 순서는 보장하지 않는다 — 읽을 범위를 넓힐 때 쓴다 (app/reader.py)"""
    version = os.getenv("INDEX_VERSION")
    if not version:
        raise RuntimeError("INDEX_VERSION이 설정되지 않았습니다")
    if not doc_ids:
        return {}
    # 읽기만 하는 조회라 거래를 열고 닫지 않는다(자동 커밋): DB 왕복이 줄어 조회가 약 0.42초 → 0.21초 (개발 묶음 30문항)
    with engine.connect() as conn:
        conn = conn.execution_options(isolation_level="AUTOCOMMIT")
        rows = conn.execute(DOC_CHUNKS_SQL, {"version": version, "ids": list(doc_ids), "langs": chunk_languages(question)}).all()
    out: dict[str, list[dict]] = {}
    for doc_id, chunk in rows:
        out.setdefault(doc_id, []).append(chunk)
    return out
