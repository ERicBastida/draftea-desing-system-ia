"""Build the progress dashboard's data from the repo. Re-run after any change, then re-upload.

    python3 -I specs/dashboard/build_data.py

Measured: words per deliverable, ADR count, transcript count, task checkboxes. Estimated: the
completeness % per deliverable and per brief question (ESTIMATE below, edited by hand).
"""
import json, os, re, datetime, pathlib

ROOT = pathlib.Path(__file__).resolve().parents[2]
OUT = ROOT / "specs/dashboard/data"
OUT.mkdir(parents=True, exist_ok=True)
WORDS_PER_PAGE = 500
now = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


def words(rel):
    p = ROOT / rel
    if p.is_file():
        return len(re.sub(r"<!--.*?-->", "", p.read_text(), flags=re.S).split())
    if p.is_dir():
        return sum(words(str(f.relative_to(ROOT))) for f in p.rglob("*.md"))
    return 0


def count(rel, pattern):
    p = ROOT / rel
    return len([f for f in p.glob(pattern)]) if p.is_dir() else 0


# path, limit (pages or None), what the brief asks, ESTIMATE % complete, next step
DELIVERABLES = [
    ("README.md", 1, "Design in one page: approach, 5 decisions, 3 risks, next steps", 75, "Add the not-built list from O-24; trim to 1 page"),
    ("docs/assumptions.md", 1, "Gaps, assumption taken, question for Draftea", 60, "Add the technical gaps (feed latency, corrections, residency, pull API)"),
    ("docs/architecture.md", 6, "Components, context/container/3 sequence diagrams, code organization", 85, "Review rendering; sync after any change"),
    ("docs/data-and-events.md", 5, "Stores, schemas, access patterns, consistency, event catalog", 90, "Review after O-24 answers"),
    ("docs/operations.md", 3, "Capacity math, SLOs and measurement, failure modes, rollout, cost", 90, "Replace T1 with the benchmark when run"),
    ("docs/decisions/", None, "5 to 8 ADRs, 1 page each", 90, "7 written; owner review; O-25 Kafka revisit"),
    ("specs/", None, "Specs and prompts for an AI agent: tasks, acceptance criteria, guardrails", 85, "Run /speckit-analyze"),
    ("ai/transcripts/", None, "Complete, unedited AI conversation exports", 90, "Re-run ai/export_transcripts.py right before submitting"),
    ("ai/notes.md", 1, "Where the AI was wrong, overrides, what was verified", 95, "Add any O-24 episode"),
    ("src/", None, "Optional: thinnest slice that retires the riskiest part", 100, "Not built by decision (D-41); optional in the brief"),
]
deliverables = []
for path, pages, asks, est, nxt in DELIVERABLES:
    w = words(path)
    row = {"deliverable": path, "brief_asks": asks, "complete_pct": est, "next_step": nxt,
           "words": w, "limit_pages": pages,
           "limit_words": pages * WORDS_PER_PAGE if pages else None,
           "pages_used": round(w / WORDS_PER_PAGE, 1)}
    if path == "docs/decisions/":
        row["count"] = count(path, "*.md")
    if path == "ai/transcripts/":
        row["count"] = len([f for f in (ROOT / path).iterdir() if not f.name.startswith(".")])
    deliverables.append(row)

# Brief questions: ESTIMATE of how decided (design) and how written (deliverables)
QUESTIONS = [
    ("Q1", "Bet placement and balance consistency", 100, 90),
    ("Q2", "Settling a 500k-bet market", 95, 90),
    ("Q3", "Result corrections after payout", 95, 85),
    ("Q4", "Failures and provider outages", 90, 85),
    ("Q5", "Proving the ledger was not tampered with", 95, 85),
    ("Q6", "Event contract for 5 teams", 95, 90),
    ("Q7", "What breaks first at 10x", 95, 90),
    ("Q8", "Code organization and patterns", 95, 85),
    ("Q9", "What we chose not to build", 40, 5),
]
questions = [{"question": q, "topic": t, "design_pct": d, "written_pct": w} for q, t, d, w in QUESTIONS]

# Tasks: parsed from tasks.md
tasks = []
phase = ""
for line in (ROOT / "specs/001-wallet-bet-settlement/tasks.md").read_text().splitlines():
    if line.startswith("## Phase"):
        phase = re.sub(r"^## Phase \d+: ", "", line).split(" (")[0].split(" —")[0]
    m = re.match(r"- \[( |x|X)\] (T\d{3})( \[P\])?( \[(US\d)\])? \((\w+) · (\w+)/(\d+)\) (.*)", line)
    if m:
        title = re.split(r" in `| \(data-model| through | per ", m.group(9))[0].replace("**", "")
        tasks.append({"task": m.group(2), "chain": m.group(7), "owner": m.group(6),
                      "stack_pos": int(m.group(8)), "story": m.group(5) or "—", "phase": phase,
                      "title": title[:90], "done": 1 if m.group(1) != " " else 0})

for name, data in [("deliverables", deliverables), ("questions", questions), ("tasks", tasks)]:
    (OUT / f"{name}.json").write_text(json.dumps(data, ensure_ascii=False, indent=1))
print(f"{len(deliverables)} deliverables, {len(questions)} questions, {len(tasks)} tasks → {OUT} at {now}")
