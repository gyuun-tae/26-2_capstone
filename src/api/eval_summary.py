"""측정 결과 줄의 trace 요약 (eval_dev.py가 쓴다). GPU·DB·.env 없이 불러올 수 있게 따로 둔다 (test_eval_summary.py)."""
import statistics


def trace_summary(rows: list[dict]) -> dict:
    """구절 확인·읽기·시간 요약. trace가 비어 있어도 된다 (없는 값은 0)
    - format_fail: 정리 줄을 못 읽어 대조하지 못한 줄 수 · blocked: 확인된 구절이 없어 확인 불가로 막은 줄 수
    - dropped_lines: 뺀 줄 수 · dropped_sentences: 남긴 줄에서 뺀 문장 수 · stripped_citations: 남긴 문장에서 지운 번호 수
    - moved_citations: 구절이 있는 다른 근거로 옮긴 번호 수 · kept_openers: 번호가 없지만 남긴 목록 여는 줄 수
    - read_error: 읽을 범위 넓히기가 실패한 줄 수 (그 줄은 넓히지 않은 근거로 답했다)"""
    traces = [r.get("trace") or {} for r in rows]
    quotes = [t.get("quotes") or {} for t in traces]
    totals = [r["total_s"] for r in rows if r.get("total_s") is not None]
    return {
        "format_fail": sum(1 for q in quotes if q.get("format_fail")),
        "blocked": sum(1 for q in quotes if q.get("blocked")),
        "dropped_lines": sum((q.get("dropped_unverified") or 0) + (q.get("dropped_uncited") or 0) for q in quotes),
        "dropped_sentences": sum(q.get("dropped_sentences") or 0 for q in quotes),
        "stripped_citations": sum(q.get("stripped_citations") or 0 for q in quotes),
        "moved_citations": sum(q.get("moved") or 0 for q in quotes),
        "kept_openers": sum(q.get("kept_openers") or 0 for q in quotes),
        "read_error": sum(1 for t in traces if t.get("read_error")),
        "unknown": sum(1 for r in rows if r["answer_type"] == "unknown"),
        "total_s_mean": round(statistics.mean(totals), 2) if totals else None,
    }
