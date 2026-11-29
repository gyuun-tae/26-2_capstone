"""판정 묶음(packets.jsonl)을 판정자 한 명이 읽을 만한 크기의 글 파일로 나눈다.

실행(저장소 루트):
  uv run --no-project python evaluation/judge_split.py --packets <judge/packets.jsonl> --out <판정자에게 줄 폴더> [--chars 95000]

출력(--out 폴더. 판정자에게는 이 폴더만 보여 준다)
- judge_guide.md: 판정 지침 사본
- batch_NN.md: 답변 여러 개. 답변 하나는 `# 묶음 <번호>`로 시작하고 `====` 줄로 나뉜다. 첫 줄 주석에 개수와 번호 범위
- 대응표 batches.json은 --out 폴더의 **부모 폴더**에 `<out 이름>_batches.json`으로 쓴다(판정자에게 줄 필요가 없다)
판정자마다 batch 하나를 맡겨 같은 폴더에 verdicts_NN.jsonl을 쓰게 하고(judge_brief.md), judge_merge.py로 합친다.
긴 줄은 1,500자에서 끊는다(읽기 도구가 긴 줄을 자르기 때문).
"""
import argparse
import json
from pathlib import Path
import shutil

GUIDE = Path(__file__).resolve().parent / "judge_guide.md"
WRAP = 1500
RULE = "=" * 80


def wrap(text: str, width: int = WRAP) -> str:
    out = []
    for line in text.split("\n"):
        while len(line) > width:
            cut = line.rfind(" ", 0, width)
            cut = cut if cut > width // 2 else width
            out.append(line[:cut])
            line = line[cut:].lstrip(" ")
        out.append(line)
    return "\n".join(out)


def render(p: dict) -> str:
    parts = [f"# 묶음 {p['packet']}", f"- answer_type: {p['answer_type']}", "", "## 질문", p["question"], "", "## 답변", p["answer"], "",
             "## 근거 (evidence)"]
    if not p["evidence"]:
        parts.append("(근거 없음)")
    for e in p["evidence"]:
        parts += ["", f"### 근거 [{e['n']}] — {e['title']}", e["text"]]
    return wrap("\n".join(parts))


def split(packets: list[dict], chars: int) -> list[list[tuple[str, str]]]:
    batches, current, size = [], [], 0
    for p in packets:
        text = render(p)
        if current and size + len(text) > chars:
            batches.append(current)
            current, size = [], 0
        current.append((p["packet"], text))
        size += len(text)
    if current:
        batches.append(current)
    return batches


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--packets", required=True, type=Path)
    ap.add_argument("--out", required=True, type=Path, help="판정자에게 줄 폴더")
    ap.add_argument("--chars", type=int, default=95_000, help="batch 하나의 글자 수 상한 (기본 95,000)")
    args = ap.parse_args(argv)
    packets = [json.loads(x) for x in args.packets.read_text(encoding="utf-8").splitlines() if x.strip()]
    args.out.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(GUIDE, args.out / "judge_guide.md")
    mapping = {}
    for b, group in enumerate(split(packets, args.chars), 1):
        body = f"\n\n{RULE}\n\n".join(text for _, text in group)
        (args.out / f"batch_{b:02d}.md").write_text(
            f"<!-- 답변 {len(group)}개 · 묶음 번호 {group[0][0]} ~ {group[-1][0]} -->\n\n{body}\n", encoding="utf-8")
        mapping[f"{b:02d}"] = [pid for pid, _ in group]
        print(f"batch_{b:02d}: 답변 {len(group)} · {len(body):,}자 · {body.count(chr(10)) + 3:,}줄")
    map_path = args.out.parent / f"{args.out.name}_batches.json"
    map_path.write_text(json.dumps(mapping, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"묶음 {len(packets)}개 → batch {len(mapping)}개 ({args.out}) · 대응표 {map_path}")


if __name__ == "__main__":
    main()
