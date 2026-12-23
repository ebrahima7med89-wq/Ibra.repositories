"""Ask the real assistant the questions in assistant_evals.json and check each last reply. Saves nothing.

Run it before changing the prompt, the facts or the model. Costs a few US cents a run."""
import json
import re
import uuid
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from api import assistant
from api.views import _site_org

CASES = Path(assistant.__file__).with_name("assistant_evals.json")


class Command(BaseCommand):
    help = __doc__

    def handle(self, **options):
        if not assistant.configured():
            self.stdout.write("Assistant is off (no ANTHROPIC_API_KEY): nothing to check.")
            return
        org = _site_org()
        if org is None:
            raise CommandError("Create the organization first.")
        failed = 0
        cases = json.loads(CASES.read_text(encoding="utf-8"))
        for case in cases:
            history = []
            for message in case["ask"]:
                history.append(assistant.answer(org, message, uuid.uuid4(), history=list(history)))
            turn = history[-1]
            tools = [s["step"] for t in history for s in t.steps if s.get("ok")]
            problems = [f"missing: {p}" for p in case.get("must", []) if not re.search(p, turn.reply, re.I)]
            problems += [f"should not say: {p}" for p in case.get("must_not", []) if re.search(p, turn.reply, re.I)]
            if "tool" in case and case["tool"] not in tools:
                problems.append(f"did not use {case['tool']}")
            if any("error" in t.flags for t in history):
                problems.append("the AI could not be reached")
            failed += bool(problems)
            self.stdout.write(f"{'FAIL' if problems else 'ok  '} {case['name']}")
            for p in problems:
                self.stdout.write(f"       {p}\n       reply: {turn.reply}")
        if failed:
            raise CommandError(f"{failed} of {len(cases)} checks failed. Fix them before going live.")
        self.stdout.write(f"All {len(cases)} checks passed.")
