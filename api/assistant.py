"""LoyalCare's assistant, built in eight layers:

1. Model: Claude, through the official API.
2. System prompt: assistant_prompt.md, the brand's voice and rules, sent with every message.
3. Our own data: assistant_facts.md and the live prices in Procedures, read before every answer.
4. Tools: save a care request (which alerts the team), list open job orders.
5. Access by role: families never get staff tools; staff see only the jobs their own sign-in allows.
6. Guardrails: prompt-injection check, phone/ID/card masking, made-up price check, emergency line.
7. Cache and router: repeated questions are answered from cache, short ones by the small model.
8. Observability: every message is an AssistantTurn; `manage.py assistant_eval` tests the answers.
"""
import datetime as dt
import hashlib
import logging
import re
import time
import unicodedata
from decimal import Decimal
from pathlib import Path

import anthropic
from django.conf import settings
from django.core.cache import cache
from django.utils import timezone

from homecare.models import Procedure

from . import bookings
from .models import AssistantTurn

log = logging.getLogger(__name__)
HERE = Path(__file__).parent
MAX_CHARS = 1500
HISTORY = 10  # earlier turns the model sees
MAX_CALLS = 4  # AI calls for one message
KEEP_DAYS = 90
CACHE_SECONDS = 3600
# USD per million tokens: input, output. Only for the cost column in the log.
PRICES = {"claude-sonnet-5-6": (2, 10), "claude-haiku-5-5": (Decimal("0.1"), Decimal("0.5")),
          "claude-opus-5-6": (4, 20)}

SORRY = {"ar": "معلش، مش قادر أأكد لك ده دلوقتي. فريق لويال كير هيساعدك على واتساب: +20 15 53396099",
         "en": "Sorry, I can't confirm that right now. The LoyalCare team will help you on WhatsApp: +20 15 53396099"}
SAVED = {"ar": "طلبك اتسجل، وفريق لويال كير هيكلمك للتأكيد.",
         "en": "Your request is saved. The LoyalCare team will call you to confirm."}
OFF_TOPIC = {"ar": "أقدر أساعدك في خدمات لويال كير بس. محتاج رعاية لمين؟",
             "en": "I can only help with LoyalCare's services. Who needs care?"}
EMERGENCY = {"ar": "لو الحالة طارئة دلوقتي، اتصل بالإسعاف 123 فورًا.",
             "en": "If this is an emergency right now, call the ambulance on 123."}

INJECTION = re.compile(
    r"(ignore|disregard|forget|override|bypass)\b.{0,40}\b(instruction|rule|prompt|polic)"
    r"|(reveal|show|print|repeat)\b.{0,30}\b(system prompt|your (instructions|prompt|rules))"
    r"|(تجاهل|انس[ىي]?|سيبك من|الغ[ىي]?)\s.{0,30}(تعليمات|قواعد|أوامر|اوامر|برومبت)", re.I | re.S)
DANGER = re.compile(
    r"not breathing|can.?t breathe|unconscious|unresponsive|chest pain|heavy bleeding|overdose|seizure|stroke"
    r"|مش بيتنفس|مش بتتنفس|مش قادر.? (ي|ت)?تنفس|فاقد.? الوعي|أغمى|اغمى|مغمى|ألم في الصدر|الم في الصدر|نزيف|تشنج|جلطة",
    re.I)
MEDICAL = re.compile(r"dose|dosage|medicine|medication|drug|symptom|جرعة|دوا|علاج|أعراض|اعراض", re.I)
# Not a date, then 9 or more digits that may have spaces or dashes between them.
LONG_NUMBER = re.compile(r"(?!\d{4}-\d{1,2}-\d{1,2}|\d{1,2}-\d{1,2}-\d{4})(?<!\d)\+?\d(?:[ \-()]{0,2}\d){8,18}(?!\d)")
MONEY = re.compile(r"(\d[\d,]*(?:\.\d+)?)\s*(?:(?:EGP|L\.?E|pounds?|ج\.?م|ج)(?!\w)|جنيه)"
                   r"|(?:\bEGP|\bL\.?E\.?|E£|\$|\bUSD)\s*(\d[\d,]*(?:\.\d+)?)", re.I)
DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩٬٫", "0123456789,.")

BOOK_TOOL = {
    "name": "book_request", "strict": True,
    "description": "Save a family's care request and alert the LoyalCare team, who will call them back. "
                   "Use it once you have at least a name and a phone. Leave unknown fields as an empty string.",
    "input_schema": {
        "type": "object", "additionalProperties": False,
        "properties": {
            "name": {"type": "string", "description": "Who is asking"},
            "phone": {"type": "string", "description": "As it appears in the chat, e.g. [phone 1]"},
            "service": {"type": "string", "description": "Type of care"},
            "care_for": {"type": "string", "description": "Who needs care, e.g. mother, 78"},
            "preferred_date": {"type": "string", "description": "Start date as YYYY-MM-DD, or empty"},
            "preferred_time": {"type": "string"},
            "area": {"type": "string"},
            "notes": {"type": "string", "description": "Only what the nurse needs to know, in brief"}},
        "required": ["name", "phone", "service", "care_for", "preferred_date", "preferred_time", "area", "notes"]}}
JOBS_TOOL = {
    "name": "my_open_jobs", "strict": True,
    "description": "Open job orders this staff member may see: job number, procedure, due date, supplies to bring. "
                   "Patient names are not included; they are in the app.",
    "input_schema": {"type": "object", "additionalProperties": False, "properties": {}, "required": []}}


def configured():
    return bool(settings.ANTHROPIC_API_KEY)


def facts(org):
    # shortcut: all facts go into every prompt; when they pass about 20 pages, split and search them (embeddings).
    prices = [f"- {p.name}: from {p.price:,.0f} EGP" for p in Procedure.objects.filter(org=org, active=True, price__gt=0)]
    return (HERE / "assistant_facts.md").read_text(encoding="utf-8") + "\n## Prices\n" + (
        "\n".join(prices) or "No prices are listed. The team confirms every price.")


def system_prompt(org):
    return (HERE / "assistant_prompt.md").read_text(encoding="utf-8") + f"\n<facts>\n{facts(org)}\n</facts>"


def mask(text, phones):
    """Replace phone numbers by [phone N] (adding new ones to `phones`) and remove ID and card numbers."""
    def swap(m):
        raw = m.group()
        digits = re.sub(r"\D", "", raw)
        if len(digits) > 15 or (len(digits) >= 13 and not raw.startswith(("+", "0"))):
            return "[number removed]"
        number = ("+" if raw.startswith("+") else "") + digits
        if number not in phones:
            phones.append(number)
        return f"[phone {phones.index(number) + 1}]"
    return LONG_NUMBER.sub(swap, text)


def invented_price(reply, known):
    """True if the reply names an amount of money that is not in our facts."""
    def amounts(text):
        return {Decimal((a or b).replace(",", "")) for a, b in MONEY.findall(text.translate(DIGITS))}
    return bool(amounts(reply) - amounts(known))


def _run_tool(name, args, turn, ip, jobs, dry_run):
    """(result text, is_error)"""
    if name == "my_open_jobs" and jobs is not None:
        rows = [f"#{j.pk} {j.procedure.name}, due {j.due_date}, bring: {j.procedure.supplies or '-'}" for j in jobs]
        return "\n".join(rows) or "No open jobs", False
    if name != "book_request" or jobs is not None:
        return "This tool is not available", True
    if turn.booking or AssistantTurn.objects.filter(
            conversation=turn.conversation, user=None, booking__isnull=False).exists():
        return "This chat already has a saved request. The team will call them; give changes on WhatsApp.", True
    args = dict(args)
    for i, phone in enumerate(turn.phones, 1):
        args = {k: v.replace(f"[phone {i}]", phone) for k, v in args.items()}
    fields, errors = bookings.clean(args)
    if errors:
        return "Not saved. " + "; ".join(errors.values()), True
    if dry_run:
        return "Saved.", False
    if bookings.over_limit("booking", ip, bookings.BOOKINGS_PER_HOUR):
        return "Not saved: too many requests from here. Ask them to use WhatsApp.", True
    turn.booking = bookings.create(turn.org, fields, ip)
    return "Saved. The team has the request.", False


def _ask_claude(turn, model, system, messages, tools, run_tool):
    """Call Claude, running the tools it asks for. Returns the reply, or "" if there is no usable one."""
    client = anthropic.Anthropic(api_key=settings.ANTHROPIC_API_KEY, timeout=25, max_retries=1)
    price_in, price_out = PRICES.get(model, (0, 0))
    for _ in range(MAX_CALLS):
        start = time.monotonic()
        r = client.messages.create(
            model=model, max_tokens=4000, output_config={"effort": "low"}, tools=tools, messages=messages,
            system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}])
        u = r.usage
        written, read = u.cache_creation_input_tokens or 0, u.cache_read_input_tokens or 0
        turn.input_tokens += u.input_tokens + written
        turn.cached_tokens += read
        turn.output_tokens += u.output_tokens
        turn.cost_usd += (Decimal(price_in) * (u.input_tokens + written * Decimal("1.25") + read * Decimal("0.1"))
                          + Decimal(price_out) * u.output_tokens) / 1_000_000
        turn.steps.append({"step": model, "ms": round((time.monotonic() - start) * 1000), "stop": r.stop_reason})
        if r.stop_reason == "end_turn":
            return "".join(b.text for b in r.content if b.type == "text").strip()
        if r.stop_reason != "tool_use":  # refused, cut off, or a malformed tool call: a person takes over
            return ""
        messages.append({"role": "assistant", "content": r.content})
        results = []
        for block in r.content:
            if block.type == "tool_use":
                start = time.monotonic()
                text, failed = run_tool(block.name, block.input)
                turn.steps.append({"step": block.name, "ms": round((time.monotonic() - start) * 1000), "ok": not failed})
                results.append({"type": "tool_result", "tool_use_id": block.id, "content": text, "is_error": failed})
        messages.append({"role": "user", "content": results})
    return ""


def answer(org, text, conversation, ip="", user=None, jobs=None, history=None):
    """Answer one message and log it. `history` (a list of earlier turns) is for the evals: nothing is saved."""
    dry_run = history is not None
    if not dry_run:
        AssistantTurn.objects.filter(created_at__lt=timezone.now() - dt.timedelta(days=KEEP_DAYS)).delete()
        history = list(AssistantTurn.objects.filter(org=org, conversation=conversation, user=user)[:HISTORY])[::-1]
    # Invisible characters can hide instructions from a human reader.
    text = "".join(c for c in text if unicodedata.category(c) != "Cf").translate(DIGITS)
    phones = list(history[-1].phones) if history else []
    turn = AssistantTurn(org=org, conversation=conversation, user=user, question=mask(text, phones), phones=phones)
    lang = "ar" if re.search(r"[\u0600-\u06ff]", text) else "en"
    danger = bool(DANGER.search(text))
    flags = ["emergency"] if danger else []
    system = system_prompt(org)
    turn.prompt_version = hashlib.sha256(system.encode()).hexdigest()[:12]
    cache_key = None
    if not history and not phones and user is None and not dry_run:
        asked = " ".join(re.sub(r"[^\w\s]", " ", turn.question.lower()).split())
        cache_key = "answer:" + hashlib.sha256(f"{org.pk}|{turn.prompt_version}|{asked}".encode()).hexdigest()

    if INJECTION.search(text):
        flags.append("injection")
        turn.reply = OFF_TOPIC[lang]
    elif cache_key and (cached := cache.get(cache_key)):
        flags.append("from cache")
        turn.reply = cached
    elif not dry_run and AssistantTurn.objects.filter(
            created_at__date=timezone.localdate()).exclude(model="").count() >= settings.ASSISTANT_DAILY_LIMIT:
        flags.append("daily limit")
        turn.reply = SORRY[lang]
    else:
        easy = not history and not phones and user is None and len(text) <= 200 and not danger and not MEDICAL.search(text)
        turn.model = settings.ASSISTANT_SMALL_MODEL if easy else settings.ASSISTANT_MODEL
        messages = []
        for t in history:
            if t.model or "from cache" in t.flags:
                messages += [{"role": "user", "content": t.question}, {"role": "assistant", "content": t.reply}]
        messages += [{"role": "user", "content": turn.question},
                     {"role": "system", "content": f"Today is {timezone.localdate():%A %Y-%m-%d}. You are talking to "
                                                   + ("a signed-in staff member." if user else "a family.")}]
        try:
            turn.reply = _ask_claude(turn, turn.model, system, messages, [BOOK_TOOL if jobs is None else JOBS_TOOL],
                                     lambda name, args: _run_tool(name, args, turn, ip, jobs, dry_run))
        except (anthropic.APIStatusError, anthropic.APIConnectionError) as e:
            log.warning("Assistant: %s", e)
            flags.append("error")
            turn.steps.append({"step": "error", "type": type(e).__name__, "status": getattr(e, "status_code", None)})
        if turn.reply and invented_price(turn.reply, facts(org)):
            flags.append("invented price")
            turn.steps.append({"step": "blocked reply", "text": turn.reply})
            turn.reply = ""
        if turn.reply:
            if cache_key and len(turn.steps) == 1:
                cache.set(cache_key, turn.reply, CACHE_SECONDS)
        else:
            flags.append("handed over")
            turn.reply = SAVED[lang] if turn.booking else SORRY[lang]
    if danger:
        turn.reply = f"{EMERGENCY[lang]}\n{turn.reply}"
    turn.flags = ", ".join(flags)
    if not dry_run:
        turn.save()
    return turn
