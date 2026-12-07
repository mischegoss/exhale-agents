"""Demo CLI.

    python -m exhale offload      # the 60-second voice note, end to end
    python -m exhale insights     # a week of check-ins -> verified themes -> editor gate
    python -m exhale admin        # visit prep sheet + insurance appeal behind the caregiver gate
    python -m exhale handoff      # one messy request -> supervisor -> Offload, Admin, Support, with a trace
    python -m exhale triage       # ten support tickets through the triage workflow
    python -m exhale audit        # print and verify the audit log
    python -m exhale autonomy     # approval evidence per action, and whether it may move up or down a rung
    python -m exhale serve        # the Monday demo at http://127.0.0.1:8000 (sandbox at /playground.html)
"""

from __future__ import annotations

import json
import sys

from . import DATA_DIR
from .runtime import Runtime


def _hr(title: str) -> None:
    print(f"\n=== {title} " + "=" * max(0, 60 - len(title)))


def offload(rt: Runtime) -> None:
    from .agents import offload as agent
    note = (DATA_DIR / "voice_note_demo.txt").read_text()
    res = agent.run(note, rt)
    _hr("1. What the caregiver said (raw, stays on their device)")
    print(note.strip())
    _hr("2. What the model saw (after pii-redact)")
    print(res.redacted_input.strip())
    _hr("3. What the caregiver sees")
    print(res.caregiver_view)
    _hr("4. Gates")
    for a in res.approvals:
        extra = f" via standing approval {a.standing_approval}" if a.standing_approval else ""
        print(f"- {a.gate:<22} {a.status:<14} approver={a.approver}{extra}: {a.summary[:70]}")
    _hr("5. Time back")
    print(f"~{res.minutes_saved:.0f} min saved, ~{res.review_minutes:.0f} min reviewing, "
          f"net {res.minutes_saved - res.review_minutes:.0f} min")
    _hr("6. Audit record")
    print(json.dumps(res.audit, indent=2))


def insights(rt: Runtime) -> None:
    from .agents import insights as agent
    rows = [json.loads(l) for l in (DATA_DIR / "checkins_week.jsonl").read_text().splitlines() if l.strip()]
    res = agent.run(rows, rt)
    _hr(f"Themes from {len(rows)} check-ins ({res.status})")
    for t in res.themes:
        print(f"\n{t.title}  (n={t.count}; sources {', '.join(t.source_ids)})\n  {t.summary}")
        for q in t.quotes:
            print(f'  > "{q["text"]}" [{q["source_id"]}]')
    print(f"\nRejected by citation check: {len(res.rejected)}. Waiting on: {res.approval.approver}.")


def triage(rt: Runtime) -> None:
    from .workflows import support_triage
    rows = [json.loads(l) for l in (DATA_DIR / "support_tickets.jsonl").read_text().splitlines() if l.strip()]
    _hr("Support triage")
    for o in support_triage.run(rows, rt):
        flags = ",".join(o.safety_flags) or "-"
        print(f"{o.ticket_id}  {o.route:<13} owner={o.owner or '-':<13} category={o.category or '-':<16} flags={flags}")
        if o.resources:
            print("          resources shown: " + " ".join(o.resources))


def admin(rt: Runtime) -> None:
    from .agents import admin as agent
    prep = agent.prep_visit((DATA_DIR / "visit_notes.txt").read_text(), "Dr. Okafor", "December 14", rt)
    _hr("1. Doctor-visit prep sheet (stays inside Exhale, no gate)")
    print(prep.caregiver_view)
    res = agent.draft_appeal((DATA_DIR / "denial_letter.txt").read_text(), "MRI of the brain", rt)
    _hr("2. Insurance appeal draft (caregiver view)")
    print(res.caregiver_view)
    print("\nThe caregiver still needs to fill in:")
    for m in res.draft.missing_facts:
        print(f"- {m}")
    _hr("3. Trying to send it")
    try:
        agent.send_appeal(res, res.draft.body, rt)
    except agent.SendBlocked as e:
        print(f"Blocked: {e}")
    import yaml
    answers = yaml.safe_load((DATA_DIR / "appeal_answers.yaml").read_text())["answers"]
    filled = agent.fill_placeholders(res.draft.body, answers)
    print(f"Caregiver fills the blanks and approves that exact version ({res.approval.gate} gate)...")
    rt.queue.decide(res.approval.id, "caregiver", True, content=filled)
    try:
        agent.send_appeal(res, res.draft.body, rt)
    except agent.SendBlocked as e:
        print(f"Sending the unfilled draft instead: blocked: {e}")
    try:
        agent.send_appeal(res, filled + "\nP.S. added after approval.", rt)
    except agent.SendBlocked as e:
        print(f"Sending a version changed after approval: blocked: {e}")
    print(f"Sending the approved version: {agent.send_appeal(res, filled, rt).status}")
    _hr("4. Audit trail")
    for r in rt.audit.records()[-5:]:
        print(f"{r['action']:<18} decision={r['decision']:<9} gate={r['gate'] or '-':<20} {r['notes'][:60]}")


def handoff(rt: Runtime, write_docs: bool = False) -> None:
    from . import ROOT
    from .agents import supervisor
    request = (DATA_DIR / "mixed_request.txt").read_text()
    res = supervisor.run(request, rt)
    _hr("The caregiver's message")
    print(request.strip())
    _hr("Trace")
    print(res.trace.tree())
    _hr("What the caregiver gets back")
    print(res.caregiver_summary)
    _hr("Sequence diagram (Mermaid)")
    print(res.trace.mermaid())
    out = ROOT / "runs" / f"{res.trace.trace_id}.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps(res.trace.to_dict(), indent=2))
    print(f"\nTrace saved to {out.relative_to(ROOT)}")
    if write_docs:
        doc = ROOT / "docs" / "handoff-trace.md"
        doc.write_text(
            "# Multi-agent handoff: one request, traced\n\n"
            "Generated by `python -m exhale handoff --docs` from the synthetic request in "
            "[`mixed_request.txt`](../data/synthetic/mixed_request.txt). Every span below was PII-checked "
            "before it was written, and every audit record from the run carries the same trace id.\n\n"
            "## Sequence\n\n```mermaid\n" + res.trace.mermaid() + "\n```\n\n"
            "## Trace tree\n\n```text\n" + res.trace.tree().replace(res.trace.trace_id, "<trace id>") + "\n```\n")
        print(f"Docs written to {doc.relative_to(ROOT)}")


def audit(rt: Runtime) -> None:
    for r in rt.audit.records():
        print(f"{r['ts']}  {r['agent']:<15} {r['action']:<20} decision={r['decision']:<10} gate={r['gate'] or '-'}")
    ok, why = rt.audit.verify()
    print(f"\nHash chain: {'intact' if ok else 'BROKEN'} ({why}), {len(rt.audit.records())} records")


def autonomy(rt: Runtime) -> None:
    """Readiness report from the approval decisions in this runtime's audit log."""
    from .autonomy import readiness, report_markdown
    print("Approval evidence per gated action (from the audit log). Recommendations only:")
    print("a person changes the policy, by pull request.\n")
    print("\n".join(report_markdown(readiness(rt.audit.records()))))


def serve(port: int = 8000) -> None:
    """Local playground: same page as the browser version, backed by this Python process.
    Set EXHALE_BACKEND=claude to run the agents on Claude instead of the offline stand-in."""
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    from . import ROOT, demo_api
    from .llm import DEFAULT_MODEL

    pages = {p: (ROOT / "site_src" / f).read_text().encode()
             for p, f in (("/", "monday.html"), ("/index.html", "monday.html"), ("/playground.html", "playground.html"))}

    class Handler(BaseHTTPRequestHandler):
        def _send(self, code: int, body: bytes, ctype: str) -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            path = self.path.split("?")[0]
            if path in pages:
                self._send(200, pages[path], "text/html; charset=utf-8")
            elif path == "/api/ping":
                name = json.loads(demo_api.handle(json.dumps({"op": "info"})))["backend"]
                self._send(200, json.dumps({"mode": "local", "backend": name, "model": DEFAULT_MODEL}).encode(), "application/json")
            else:
                self._send(404, b"not found", "text/plain")

        def do_POST(self):
            if self.path != "/api":
                return self._send(404, b"not found", "text/plain")
            n = int(self.headers.get("Content-Length", 0))
            if n > 100_000:
                return self._send(413, b"too large", "text/plain")
            out = demo_api.handle(self.rfile.read(n).decode())
            self._send(200, out.encode(), "application/json")

        def log_message(self, fmt, *args):  # keep request bodies (caregiver text) out of the console
            pass

    srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    print(f"Exhale Monday demo on http://127.0.0.1:{port}  (Ctrl+C to stop)")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


def main(argv: list[str]) -> int:
    cmds = {"offload": offload, "admin": admin, "handoff": handoff, "insights": insights, "triage": triage, "audit": audit,
            "autonomy": autonomy}
    if argv and argv[0] == "serve":
        serve(int(argv[1]) if len(argv) > 1 else 8000)
        return 0
    if not argv or argv[0] not in cmds:
        print(__doc__)
        return 2
    rt = Runtime()
    print(f"[backend: {rt.backend.name}]")
    if argv[0] == "handoff":
        handoff(rt, write_docs="--docs" in argv)
    else:
        cmds[argv[0]](rt)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
