"""측정 요약(trace_summary) 확인 (GPU·DB·.env 없이, 지어낸 줄만): uv run python test_eval_summary.py"""
from eval_summary import trace_summary

rows = [
    {"answer_type": "answer", "total_s": 1.0, "trace": {"read_added": 2, "quotes": {
        "kept": 2, "dropped_unverified": 1, "dropped_uncited": 1, "dropped_sentences": 2, "stripped_citations": 1,
        "moved": 3, "kept_openers": 2, "format_fail": False, "blocked": False}}},
    {"answer_type": "unknown", "total_s": 3.0, "trace": {"read_added": 0, "read_error": "RuntimeError", "quotes": {
        "kept": 0, "dropped_unverified": 2, "dropped_uncited": 0, "dropped_sentences": 0, "stripped_citations": 0,
        "format_fail": False, "blocked": True}}},
    {"answer_type": "answer", "total_s": 2.0, "trace": {"quotes": {"total": 0, "verified": 0, "format_fail": True, "blocked": False}}},
    {"answer_type": "clarify", "total_s": None},  # trace 없음 · 시간 없음
]
s = trace_summary(rows)
assert s == {"format_fail": 1, "blocked": 1, "dropped_lines": 4, "dropped_sentences": 2, "stripped_citations": 1,
             "moved_citations": 3, "kept_openers": 2,
             "read_error": 1, "unknown": 1, "total_s_mean": 2.0}, s
assert trace_summary([])["total_s_mean"] is None and trace_summary([])["blocked"] == 0

# faq_answers.py 이어서 실행: 첫 줄의 색인·설정이 다르면 멈춘다 (불러와도 .env·GPU를 쓰지 않는다)
from pathlib import Path  # noqa: E402
import faq_answers  # noqa: E402
env = {"RAG_READ": "doc", "RAG_K": "5"}
head = {"meta": True, "index_version": "idx-a", "env": env}
faq_answers.check_resume(Path("answers_x.jsonl"), head, "idx-a", dict(env))  # 같으면 그대로
for index, other in (("idx-b", env), ("idx-a", {**env, "RAG_READ": "chunk"}), ("idx-a", {**env, "RAG_CHUNK_CHARS": "3000"})):
    try:
        faq_answers.check_resume(Path("answers_x.jsonl"), head, index, other)
    except SystemExit as e:
        assert "다릅니다" in str(e)
    else:
        raise AssertionError(f"설정이 다른데 멈추지 않음: {index} {other}")
# 머리에 남기는 설정에는 실제로 쓰는 글자 예산·청크 상한·근거 수가 기본값까지 들어간다
import os  # noqa: E402
import tempfile  # noqa: E402
tmp = tempfile.mkdtemp()
os.environ["DATABASE_URL"] = f"sqlite:///{tmp}/test.db"
os.environ["CHROMA_PATH"] = f"{tmp}/chroma"
for name in ("RAG_READ_CHARS", "RAG_CHUNK_CHARS", "RAG_K"):
    os.environ.pop(name, None)
assert faq_answers.effective_env("read") == {**faq_answers.VERSIONS["read"], "RAG_READ_CHARS": "4500", "RAG_CHUNK_CHARS": "3000", "RAG_K": "5"}
os.environ["RAG_K"] = "7"
assert faq_answers.effective_env("v1")["RAG_K"] == "7" and faq_answers.effective_env("v1")["RAG_MAX_LAW"] == "0"
print("ok")
