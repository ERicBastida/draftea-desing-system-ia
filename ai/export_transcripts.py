"""Export the Claude Code session transcripts of this project into ai/transcripts/.

    python3 -I ai/export_transcripts.py

For each session it writes two files:
- <id>.jsonl  the complete transcript, every message and tool result, with personal data
              redacted (nothing else is changed or removed);
- <id>.md     a readable rendering: user and assistant messages in full, tool calls by name and
              input, tool results cut to their first lines (the full text is in the .jsonl).

Redactions (the brief forbids personal or confidential data in transcripts):
- e-mail addresses → <email>
- the local account name in paths → <user>
- account and organization UUIDs from tool results → <account-id>
Re-run before submitting: the session keeps growing until then.
"""
import json
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
SRC = pathlib.Path.home() / ".claude/projects" / ("-" + str(ROOT).strip("/").replace("/", "-"))
OUT = ROOT / "ai/transcripts"
USER = pathlib.Path.home().name

EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
ACCOUNT = re.compile(r'("(?:owner_account_id|account_id|org_id|organization_id)"\s*:\s*")[0-9a-f-]{36}')
KEEP_EMAILS = {"noreply@anthropic.com"}


def redact(text: str) -> str:
    text = EMAIL.sub(lambda m: m.group(0) if m.group(0) in KEEP_EMAILS else "<email>", text)
    text = text.replace(USER, "<user>")
    return ACCOUNT.sub(r"\1<account-id>", text)


def blocks(content):
    if isinstance(content, str):
        return [{"type": "text", "text": content}]
    return content or []


def render(lines):
    out = []
    for raw in lines:
        try:
            rec = json.loads(raw)
        except json.JSONDecodeError:
            continue
        msg = rec.get("message") or {}
        role = msg.get("role") or rec.get("type")
        if role not in ("user", "assistant"):
            continue
        for b in blocks(msg.get("content")):
            kind = b.get("type")
            if kind == "text" and b.get("text", "").strip():
                out.append(f"### {role}\n\n{b['text'].strip()}\n")
            elif kind == "tool_use":
                inp = json.dumps(b.get("input", {}), ensure_ascii=False)
                out.append(f"**tool call** `{b.get('name')}`\n\n```json\n{inp[:4000]}\n```\n")
            elif kind == "tool_result":
                body = b.get("content")
                if isinstance(body, list):
                    body = "\n".join(x.get("text", "") for x in body if isinstance(x, dict))
                first = "\n".join(str(body or "").splitlines()[:15])
                out.append(f"<details><summary>tool result</summary>\n\n```\n{first}\n```\n</details>\n")
    return "\n".join(out)


def main():
    files = sorted(SRC.glob("*.jsonl"))
    if not files:
        sys.exit(f"no transcripts in {SRC}")
    OUT.mkdir(parents=True, exist_ok=True)
    for f in files:
        text = redact(f.read_text(encoding="utf-8"))
        (OUT / f.name).write_text(text, encoding="utf-8")
        (OUT / f"{f.stem}.md").write_text(
            f"# Session {f.stem}\n\nComplete transcript: `{f.name}` (redacted only for personal data).\n\n"
            + render(text.splitlines()), encoding="utf-8")
        print(f"{f.name}: {len(text):,} chars")


if __name__ == "__main__":
    main()
