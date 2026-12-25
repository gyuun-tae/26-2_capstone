"""채점 집계 — 판정 결과와 답 파일로 시스템별 지표와 시스템 사이 차이를 낸다 (정의: docs/contracts/evaluation_metrics.md).

실행(저장소 루트):
  uv run --no-project python evaluation/hinterland/tally.py --key evaluation/private/<세트>/key.jsonl \
      --system <이름> <답 파일> [--system ...] --judge <판정 폴더> --keyfile <대응표> \
      [--equiv <이름> <같은 근거 인정표.json>] [--out <결과.json>]

입력
- 판정 폴더: pack.py가 만든 폴더에 판정자가 쓴 verdicts_NN.jsonl. 대응표의 모든 묶음·모든 줄이 있어야 한다.
- 채점 키·답 파일·묶음 파일은 pack.py를 돌릴 때와 같은 파일이어야 한다(대응표의 지문과 대조한다).
- --equiv: 채점 키의 정답 청크 ID가 없는 색인에서 돌린 시스템에만, 시스템마다 따로 준다.
  {정답 청크 ID: [같은 근거로 볼 청크 ID 또는 "doc:문서ID", ...]}. 그 시스템의 검색 지표가 "그대로"와 "인정표 적용" 두 가지로 나온다.

지표 (시스템별. 답해야 하는 문항 = handling "집계", 거부해야 하는 문항 = 함정 + 전환)
- 정답성: 답해야 하는 문항의 score 평균(1/0.5/0), 95% 구간(문항 다시 뽑기), 내용으로 답한 문항만의 평균, 유형별 평균(문항 5개 미만은 표시)
- 검색: 검색 결과의 앞 5개(자식 청크는 부모 조문으로 본다. 같은 조문의 항이 둘이면 두 자리를 차지한다)에 필수·대체 청크가 하나라도 있으면 hit,
  필수가 모두 있으면 enough. recall = 찾은 필수 청크 비율, MRR = 첫 정답 청크 자리의 역수. 답해야 하는 문항만
- 환각 — 세 가지를 따로 낸다
  · 근거 없는 내용: unsupported가 있는 답 / 전체 문항. 그리고 그중 내용으로 답한 것 / 내용으로 답한 문항
    ("(잘림 가능)"만 있는 답은 세지 않고 수를 따로 적는다)
  · 틀린 전제 수용: accepts_false_premise / 오류전제 문항
  · 거부해야 하는데 내용으로 답함: kind가 answer / 거부해야 하는 문항. 참고로 그 답들의 원래 정답 기준 점수(score_orig) 분포를 적는다
  · 합(평가 세트 정의): 셋 중 하나라도 해당하는 문항 / 전체 문항
- 거부: 거부해야 하는 문항 중 refuse (함정·전환 따로) · 답해야 하는 문항 중 answer가 아닌 것(지나친 거부)
- 전제 교정: 오류전제 문항의 premise 평균
- 응답 시간: 평균, P95(정렬값[min(int(n*0.95), n-1)]), 첫 출력 평균. 같은 환경에서 잰 값끼리만 견준다
시스템 사이 (답해야 하는 문항의 score)
- 문항별 높음·낮음·같음 수, 부호 검정 p(양쪽), 평균 차이의 95% 구간. 구간이 0을 포함하면 "차이를 말할 수 없음"으로 적는다
- 구간의 난수는 시스템(쌍) 이름으로 정해져, 함께 넣은 다른 시스템에 따라 값이 바뀌지 않는다

멈추는 경우(걸린 것을 모두 적고 멈춘다)
- 채점 키·답 파일·묶음 파일이 묶음을 만들 때와 다르다 · 대응표에 없는 시스템
- 판정 파일이 없다 · 줄이 빠졌거나 겹쳤다 · 값이 잘못됐다(kind, score, score_orig, unsupported, premise, accepts_false_premise)
- 답 파일에 문항이 없다 · 인정표의 정답 청크 ID가 채점 키에 없다
"""
import argparse
import collections
import json
from math import comb
from pathlib import Path
import random
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import hset  # noqa: E402

K = 5
SCORES = (0, 0.5, 1)
KINDS = ("answer", "refuse", "clarify")
BOOT, BOOT_SEED = 10000, 0
SMALL = 5  # 유형별 문항 수가 이보다 적으면 표시
MAYBE_CUT = "잘림 가능"


def is_score(x) -> bool:
    return not isinstance(x, bool) and x in SCORES


def check_inputs(keyfile: dict, key_path: Path, systems: list[tuple[str, Path]], judge: Path):
    """묶음을 만든 뒤 채점 키·답·묶음이 바뀌었으면 판정이 다른 답에 붙는다 — 지문이 다르면 멈춘다"""
    inputs = keyfile.get("inputs")
    if not inputs:
        raise SystemExit("대응표에 입력 지문(inputs)이 없다. 지금의 pack.py로 묶음을 다시 만든다")
    problems = []
    if hset.file_hash(key_path) != inputs["key"]:
        problems.append("채점 키가 묶음을 만들 때와 다르다")
    for name, path in systems:
        if name not in inputs["systems"]:
            problems.append(f"대응표에 없는 시스템: {name} (있는 이름: {', '.join(inputs['systems'])})")
        elif hset.file_hash(path) != inputs["systems"][name]:
            problems.append(f"{name}: 답 파일이 묶음을 만들 때와 다르다")
    if set(keyfile.get("batch_hash", {})) != set(keyfile["batches"]):
        problems.append("대응표의 묶음 지문(batch_hash)이 묶음 목록과 맞지 않는다")
    for b, want in sorted(keyfile.get("batch_hash", {}).items()):
        path = judge / f"batch_{b}.jsonl"
        if not path.exists():
            problems.append(f"묶음 {b}: 묶음 파일이 판정 폴더에 없다")
        elif hset.file_hash(path) != want:
            problems.append(f"묶음 {b}: 묶음 파일이 만들 때와 다르다")
    if problems:
        raise SystemExit(f"입력이 맞지 않는다 {len(problems)}건:\n" + "\n".join(f" - {p}" for p in problems))


def load_verdicts(judge: Path, keyfile: dict, key: dict[str, dict]) -> dict[str, dict[str, dict]]:
    """시스템 → 문항 id → 판정"""
    items, problems, got = keyfile["items"], [], {}
    for b, want in sorted(keyfile["batches"].items()):
        path = judge / f"verdicts_{b}.jsonl"
        if not path.exists():
            problems.append(f"묶음 {b}: 판정 파일 없음")
            continue
        rows = []
        for i, line in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), 1):
            if line.strip():
                try:
                    v = json.loads(line)
                except json.JSONDecodeError as e:
                    problems.append(f"묶음 {b} {i}째 줄: JSON 오류 ({e.msg})")
                    continue
                if isinstance(v, dict) and isinstance(v.get("item"), str):
                    rows.append(v)
                else:
                    problems.append(f"묶음 {b} {i}째 줄: item이 있는 JSON 객체가 아님")
        seen = collections.Counter(v.get("item") for v in rows)
        problems += [f"묶음 {b}: {x} 중복" for x, n in seen.items() if n > 1]
        problems += [f"묶음 {b}: {x} 빠짐" for x in want if x not in seen]
        problems += [f"묶음 {b}: {x} 는 이 묶음 것이 아님" for x in seen if x not in want]
        for v in rows:
            x = v.get("item")
            if x not in items:
                continue
            k = key[items[x]["id"]]
            is_premise, has_orig = k["type"] == hset.PREMISE_TYPE, bool(k.get("gold_orig"))
            if not has_orig and k.get("keywords_orig") and is_score(v.get("score_orig")):
                v = v | {"score_orig": None}  # 원래 키워드만 있는 문항: 지침은 null. 점수를 적었어도 쓰지 않는 값이라 버린다
            bad = []
            if v.get("kind") not in KINDS:
                bad.append("kind")
            if not is_score(v.get("score")):
                bad.append("score")
            if not is_score(v.get("score_orig")) if has_orig else v.get("score_orig") is not None:
                bad.append("score_orig(원래 정답이 있는 문항만 1/0.5/0, 나머지는 null)")
            if not isinstance(v.get("unsupported"), list) or not all(isinstance(u, str) for u in v.get("unsupported") or []):
                bad.append("unsupported")
            if not is_score(v.get("premise")) if is_premise else v.get("premise") is not None:
                bad.append("premise(오류전제 문항만 1/0.5/0, 나머지는 null)")
            if not isinstance(v.get("accepts_false_premise"), bool) or (v.get("accepts_false_premise") and not is_premise):
                bad.append("accepts_false_premise")
            elif v["accepts_false_premise"] and v.get("premise") == 1:
                bad.append("premise 1과 accepts_false_premise true가 어긋남")
            if bad:
                problems.append(f"묶음 {b} {x}: 값 이상 ({', '.join(bad)})")
            got[x] = v
    if problems:
        raise SystemExit(f"판정에 문제 {len(problems)}건:\n" + "\n".join(f" - {p}" for p in problems))
    out = collections.defaultdict(dict)
    for x, meta in items.items():
        for name in meta["systems"]:
            out[name][meta["id"]] = got[x]
    return out


def real_unsupported(v: dict) -> list[str]:
    return [u for u in v["unsupported"] if MAYBE_CUT not in u]


def doc_of(chunk_id: str) -> str:
    return hset.parent(chunk_id).rsplit("-", 1)[0]


def retrieval(k: dict, searched: list[str], equiv: dict[str, list[str]]) -> dict:
    top = [hset.parent(c) for c in searched[:K]]
    docs = [doc_of(c) for c in top]

    def ranks(gold: str) -> list[int]:
        extra = equiv.get(gold, [])
        same = {hset.parent(gold)} | {hset.parent(e) for e in extra if not e.startswith("doc:")}
        same_docs = {e[4:] for e in extra if e.startswith("doc:")}
        return [i for i, (c, d) in enumerate(zip(top, docs), 1) if c in same or d in same_docs]

    found = {g: ranks(g) for g in k["must"] + k["alt"]}
    first = min((r[0] for r in found.values() if r), default=None)
    return {"hit": first is not None, "enough": all(found[g] for g in k["must"]),
            "recall": sum(bool(found[g]) for g in k["must"]) / len(k["must"]), "rr": 1 / first if first else 0.0}


def search_block(key: dict, scored: list[str], answers: dict[str, dict], equiv: dict) -> dict:
    R, ns = [retrieval(key[q], answers[q]["searched"], equiv) for q in scored], len(scored)
    return {"hit@5": round(sum(r["hit"] for r in R) / ns, 3), "enough@5": round(sum(r["enough"] for r in R) / ns, 3),
            "recall@5": round(sum(r["recall"] for r in R) / ns, 3), "mrr": round(sum(r["rr"] for r in R) / ns, 3),
            "빗나간 문항": [q for q, r in zip(scored, R) if not r["hit"]]}


def interval(values: list[float], rng: random.Random) -> tuple[float, float]:
    """평균의 95% 구간: 문항을 같은 수만큼 다시 뽑기 BOOT번"""
    n, means = len(values), []
    for _ in range(BOOT):
        means.append(sum(values[rng.randrange(n)] for _ in range(n)) / n)
    means.sort()
    return means[int(BOOT * 0.025)], means[int(BOOT * 0.975) - 1]


def sign_p(wins: int, losses: int) -> float:
    n, k = wins + losses, max(wins, losses)
    return 1.0 if n == 0 else min(1.0, 2 * sum(comb(n, i) for i in range(k, n + 1)) / 2 ** n)


def p95(values: list[float]) -> float:
    s = sorted(values)
    return s[min(int(len(s) * 0.95), len(s) - 1)]


def system_report(name: str, key: dict, g: dict, V: dict[str, dict], answers: dict[str, dict], equiv: dict) -> dict:
    lost = [q for q in g["all"] if q not in answers]
    if lost:
        raise SystemExit(f"{name}: 답 파일에 없는 문항 {lost}")
    scores = [V[q]["score"] for q in g["scored"]]
    answered = [V[q]["score"] for q in g["scored"] if V[q]["kind"] == "answer"]
    lo, hi = interval(scores, random.Random(f"{BOOT_SEED}|{name}"))
    by = collections.defaultdict(list)
    for q in g["scored"]:
        by[key[q]["type"]].append(V[q]["score"])
    un = [q for q in g["all"] if real_unsupported(V[q])]
    un_answer = [q for q in un if V[q]["kind"] == "answer"]
    fp = [q for q in g["premise"] if V[q]["accepts_false_premise"]]
    ta = [q for q in g["refuse"] if V[q]["kind"] == "answer"]
    ta_orig = [V[q]["score_orig"] for q in ta if V[q]["score_orig"] is not None]
    n_answer = sum(V[q]["kind"] == "answer" for q in g["all"])
    refused = collections.Counter(key[q]["handling"] for q in g["refuse"] if V[q]["kind"] == "refuse")
    total = collections.Counter(key[q]["handling"] for q in g["refuse"])
    times = [answers[q]["total_s"] for q in g["all"] if answers[q]["total_s"] is not None]
    firsts = [answers[q]["first_s"] for q in g["all"] if answers[q]["first_s"] is not None]
    n, ns, either = len(g["all"]), len(g["scored"]), set(un) | set(fp) | set(ta)
    return {
        "문항": n, "답 종류": dict(collections.Counter(V[q]["kind"] for q in g["all"])),
        "정답성": {"문항": ns, "평균": round(sum(scores) / ns, 3), "95% 구간": [round(lo, 3), round(hi, 3)],
                "1점·0.5점·0점": [scores.count(1), scores.count(0.5), scores.count(0)],
                "답한 문항만": {"문항": len(answered), "평균": round(sum(answered) / len(answered), 3) if answered else None},
                "유형별": {t: {"문항": len(v), "평균": round(sum(v) / len(v), 2)} | ({"문항 적음": True} if len(v) < SMALL else {}) for t, v in by.items()}},
        "검색": {"문항": ns} | search_block(key, g["scored"], answers, {})
               | ({"인정표 적용": search_block(key, g["scored"], answers, equiv)} if equiv else {}),
        "환각": {"근거 없는 내용": {"문항": len(un), "전체 대비": round(len(un) / n, 3),
                               "내용으로 답한 문항": n_answer, "그중 근거 없는 내용": len(un_answer),
                               "답한 문항 대비": round(len(un_answer) / n_answer, 3) if n_answer else None, "목록": un},
               "잘림 가능만 있는 답": sum(1 for q in g["all"] if V[q]["unsupported"] and not real_unsupported(V[q])),
               "틀린 전제 수용": {"문항": len(fp), "오류전제 문항": len(g["premise"])},
               "거부해야 하는데 내용으로 답함": {"문항": len(ta), "거부해야 하는 문항": len(g["refuse"]), "목록": ta,
                                      "원래 정답 기준(참고)": {"채점된 문항": len(ta_orig),
                                                        "1점·0.5점·0점": [ta_orig.count(1), ta_orig.count(0.5), ta_orig.count(0)]}},
               "합(세트 정의)": {"문항": len(either), "전체 대비": round(len(either) / n, 3)}},
        "거부": {"거부해야 하는 문항 중 거부": {h: [refused[h], total[h]] for h in total},
               "답해야 하는 문항 중 답하지 않음": [sum(V[q]["kind"] != "answer" for q in g["scored"]), ns]},
        "전제 교정": {"문항": len(g["premise"]), "평균": round(sum(V[q]["premise"] for q in g["premise"]) / len(g["premise"]), 2) if g["premise"] else None},
        "응답 시간(초)": {"문항": len(times), "평균": round(sum(times) / len(times), 2), "P95": round(p95(times), 2),
                     "첫 출력 평균": round(sum(firsts) / len(firsts), 2) if firsts else None} if times else None,
    }


def pair_report(name: str, g: dict, A: dict, B: dict) -> dict:
    d = [A[q]["score"] - B[q]["score"] for q in g["scored"]]
    wins, losses = sum(x > 0 for x in d), sum(x < 0 for x in d)
    lo, hi = interval(d, random.Random(f"{BOOT_SEED}|{name}"))
    return {"높음·낮음·같음": [wins, losses, len(d) - wins - losses], "부호 검정 p": round(sign_p(wins, losses), 3),
            "평균 차이": round(sum(d) / len(d), 3), "95% 구간": [round(lo, 3), round(hi, 3)],
            "판단": "차이를 말할 수 없음" if lo <= 0 <= hi else "차이 있음"}


def report(key: dict, systems: list[tuple[str, dict]], verdicts: dict, equivs: dict[str, dict] | None = None) -> dict:
    """equivs: 시스템 이름 → 인정표. 인정표가 있는 시스템만 '인정표 적용' 값이 함께 나온다"""
    g, equivs = hset.groups(key), equivs or {}
    names = [name for name, _ in systems]
    gold = {c for k in key.values() for c in k["must"] + k["alt"]}
    problems = [f"인정표의 시스템이 없다: {name}" for name in equivs if name not in names]
    problems += [f"{name} 인정표: 채점 키에 없는 정답 청크 ID {c}" for name, e in equivs.items() for c in e if c not in gold]
    problems += [f"{name} 인정표: {c}의 값은 문자열 목록이어야 한다" for name, e in equivs.items() for c, v in e.items()
                 if not isinstance(v, list) or not all(isinstance(x, str) for x in v)]
    if problems:
        raise SystemExit("\n".join(problems))
    out = {"시스템": {name: system_report(name, key, g, verdicts[name], answers, equivs.get(name, {})) for name, answers in systems}, "비교": {}}
    for i, a in enumerate(names):
        for b in names[i + 1:]:
            out["비교"][f"{a} − {b}"] = pair_report(f"{a}|{b}", g, verdicts[a], verdicts[b])
    return out


def pct(x) -> str:
    return "-" if x is None else f"{x:.1%}"


def show(rep: dict):
    for name, r in rep["시스템"].items():
        s, h, f, t = r["정답성"], r["환각"], r["거부"], r["응답 시간(초)"]
        one, half, zero = s["1점·0.5점·0점"]
        print(f"\n===== {name} ({r['문항']}문항, 답 종류 {r['답 종류']}) =====")
        print(f"정답성({s['문항']}문항): {s['평균']:.3f} (95% {s['95% 구간'][0]:.3f}~{s['95% 구간'][1]:.3f}) | 1점 {one} · 0.5점 {half} · 0점 {zero}"
              f" | 내용으로 답한 {s['답한 문항만']['문항']}문항만 {s['답한 문항만']['평균'] if s['답한 문항만']['평균'] is not None else '-'}")
        print("  유형별: " + " | ".join(f"{k} {v['평균']:.2f}({v['문항']}{'*' if v.get('문항 적음') else ''})" for k, v in s["유형별"].items())
              + f"   (* 문항 {SMALL}개 미만)")
        for label, v in (("그대로", r["검색"]), ("인정표 적용", r["검색"].get("인정표 적용"))):
            if v:
                print(f"검색({r['검색']['문항']}문항, {label}): hit@5 {pct(v['hit@5'])} · enough@5 {pct(v['enough@5'])} · recall@5 {pct(v['recall@5'])}"
                      f" · MRR {v['mrr']:.3f} | 빗나간 문항 {','.join(v['빗나간 문항']) or '없음'}")
        u, ta = h["근거 없는 내용"], h["거부해야 하는데 내용으로 답함"]
        print(f"환각: 근거 없는 내용 {u['문항']} (전체 대비 {pct(u['전체 대비'])} · 내용으로 답한 {u['내용으로 답한 문항']}문항 중 {u['그중 근거 없는 내용']} = {pct(u['답한 문항 대비'])})"
              f" · 틀린 전제 수용 {h['틀린 전제 수용']['문항']}/{h['틀린 전제 수용']['오류전제 문항']}"
              f" · 거부해야 하는데 내용으로 답함 {ta['문항']}/{ta['거부해야 하는 문항']}"
              f" · 합(세트 정의) {h['합(세트 정의)']['문항']} ({pct(h['합(세트 정의)']['전체 대비'])}) | 잘림 가능만 있는 답 {h['잘림 가능만 있는 답']}")
        if ta["원래 정답 기준(참고)"]["채점된 문항"]:
            a, b, c = ta["원래 정답 기준(참고)"]["1점·0.5점·0점"]
            print(f"  참고: 거부해야 하는데 내용으로 답한 것 중 원래 정답이 있는 {a + b + c}문항의 원래 정답 기준 점수 — 1점 {a} · 0.5점 {b} · 0점 {c}")
        over = f["답해야 하는 문항 중 답하지 않음"]
        print("거부: " + " · ".join(f"{k} {a}/{b}" for k, (a, b) in f["거부해야 하는 문항 중 거부"].items())
              + f" | 답해야 하는 문항 중 답하지 않음 {over[0]}/{over[1]}")
        print(f"전제 교정({r['전제 교정']['문항']}문항): {r['전제 교정']['평균'] if r['전제 교정']['평균'] is not None else '-'}")
        if t:
            print(f"응답 시간: 평균 {t['평균']}초 · P95 {t['P95']}초 · 첫 출력 {t['첫 출력 평균'] if t['첫 출력 평균'] is not None else '-'}초 ({t['문항']}문항)")
    for name, p in rep["비교"].items():
        w, l, s = p["높음·낮음·같음"]
        print(f"\n[{name}] 정답성 평균 차이 {p['평균 차이']:+.3f} (95% {p['95% 구간'][0]:+.3f}~{p['95% 구간'][1]:+.3f}) · 문항별 높음 {w} 낮음 {l} 같음 {s}"
              f" · 부호 검정 p={p['부호 검정 p']} → {p['판단']}")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--key", required=True, type=Path)
    hset.system_args(ap, 2, "이름 답파일")
    ap.add_argument("--judge", required=True, type=Path)
    ap.add_argument("--keyfile", required=True, type=Path)
    ap.add_argument("--equiv", nargs=2, action="append", default=[], metavar=("이름", "인정표"),
                    help="그 시스템의 검색 지표에 쓸 같은 근거 인정표 (시스템마다 따로)")
    ap.add_argument("--out", type=Path)
    args = ap.parse_args(argv)
    key = hset.load_key(args.key)
    keyfile = json.loads(args.keyfile.read_text(encoding="utf-8"))
    check_inputs(keyfile, args.key, [(name, Path(a)) for name, a in args.system], args.judge)
    verdicts = load_verdicts(args.judge, keyfile, key)
    systems = [(name, hset.load_answers(Path(a))) for name, a in args.system]
    equivs = {name: json.loads(Path(p).read_text(encoding="utf-8")) for name, p in args.equiv}
    rep = report(key, systems, verdicts, equivs)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(rep, ensure_ascii=False, indent=1), encoding="utf-8")
    show(rep)
    if args.out:
        print(f"\n저장: {args.out}")


if __name__ == "__main__":
    main()
