# Nursing Roster

A web application that replaces the *Nursing Schedule* Excel workbook. Every unit's
monthly roster, the daily allocation, the meals list, department manpower and the
organization directory live in one database. People sign in with different authority
levels.

**Stack:** Python 3.12+ · Django 5.2 (LTS, supported until April 2028) · PostgreSQL (SQLite for local use)
· plain HTML/CSS/JavaScript (no front-end build step).

---

## 1. Run it on your computer (10 minutes)

You need Python 3.12 or newer (https://www.python.org/downloads/).

```bash
cd nurse-roster
python -m venv .venv
# Windows:  .venv\Scripts\activate        macOS/Linux:  source .venv/bin/activate
pip install -r requirements.txt
python -c "open('.env','w').write('DEBUG=true\n')"   # test mode, on your own computer only
python manage.py migrate
python manage.py import_workbook "Nursing Schedule.xlsx" --org "Your Hospital Name"
python manage.py create_demo_users          # one login per role, password ChangeMe!2026
python manage.py runserver
```

Open http://127.0.0.1:8000 and sign in as `admin`, `don`, `supervisor`, `headnurse`,
`charge`, `nurse` or `nurse2` (two ER staff, so you can try a swap) to see what each role can do. Change these passwords, or delete the
users, before real staff use the app.

Run the automated tests with `python manage.py test roster`.

## 2. Who can do what

| Role | Home page shows | Can do |
|---|---|---|
| **Staff** | next 14 days, request status, swaps waiting for them | request off / leave, request swaps, accept/decline colleagues' swaps |
| **Charge Nurse** | unit coverage, today's numbers | view unit roster, mark attendance for their unit |
| **Head Nurse** | requests to decide, unit coverage | approve/reject requests and swaps, edit + auto-schedule own unit, set coverage rules, submit roster |
| **Nursing Supervisor** | all units' coverage, today's staffing | view all units, mark attendance anywhere, edit the supervisor rota |
| **Director / ADON** | rosters to approve, hospital-wide coverage heatmap | view and edit every roster, approve/lock/return rosters, decide any request, set manpower |
| **Administrator** | as DON | everything, plus *Setup* (users, units, shift codes) |

The rules are in one file, `roster/permissions.py`, and change there in a few lines.

**Workflow:** Head nurse fills the roster → *Submit for approval* (the roster locks) →
DON *Approve & lock*, or *Return to draft* with a note. Every change is recorded in
*Activity* (who, when, what).

**Accounts:** in *Setup → Users* create the login. In *Setup → Memberships* give it a
role and its units, and link it to the employee so *My schedule* works.

## 3. What each workbook piece became

| Workbook | App |
|---|---|
| `Data` sheet: employee table (692 people) | *Setup → Employees* (searchable when adding someone to a roster) |
| `Data`: unit sheet map, "Selected Month" | *Setup → Units*; *Rosters → + Next period* (copies staff lists, empty shifts) |
| One tab per unit (ER, OR, ICU …) | *Rosters → unit*: the editable grid with the same sections, totals and ± hours |
| Conditional formatting (colours, duplicate IDs) | Coloured codes; dashboard warns when a person is on two rosters or double-booked on a day |
| `Allocation` | *Daily allocation*: any date, supervisors, nurses/aids per unit, interns and tech groups |
| `Meals List` | *Meals*: any date, day/night totals |
| `Department Manpower` | *Manpower*: live counts vs. required (editable by DON/Admin) |
| `Org Hierarchy` / `Org Directory` | *Organization*: built from the rosters |
| Printing / sending the sheet | *Print* (landscape) and *⬇ Excel* export on every roster |

### Requests (off duty, leave, swaps)
- **Off / leave:** *My requests → Request off duty / leave*. The head nurse sees it under *Approvals* with
  a warning if any shift would fall below its minimum. Approving writes locked cells into the roster;
  if no roster exists yet for those dates, they are applied when the period is created.
- **Swap:** pick your shift, a colleague and their date (same date = exchange; different dates = cover each
  other). The colleague accepts, then the head nurse approves and both rows update. Approval is blocked if
  the roster changed since the request.
- Requests sent after the unit's deadline (default 10 days before the period starts) are marked *late*.

### Auto-scheduler (*Roster → ⚙ Auto-schedule*)
Uses Google OR-Tools (CP-SAT), a free optimisation engine used in industrial rostering.

| Never broken | Optimised (in order of weight) |
|---|---|
| one code per person per day | every shift reaches its minimum per role (charge nurse, nurses, aids) |
| locked cells (● dot) and approved leave stay | each person close to target hours (overtime costs double) |
| no day shift after a night; a day off after DN | nights and weekend shifts shared fairly |
| max days / nights in a row (continues from last month) | no isolated single days off |
| head nurses: morning code on weekdays only | |

- **Fill empty cells** keeps everything already entered; **Rebuild** keeps only locked cells and leave.
- Anything typed by hand becomes locked automatically; use *Lock / Unlock* on a selection to change it.
- If a shift cannot be covered, the result lists exactly which days, shifts and roles are short.
- Typical run: 1–25 seconds per unit (tested on all 12 imported units, 2–67 staff, with zero rule violations).
- Each unit's rules are under *Roster → Rules & coverage*. The importer suggests starting minimums from the
  lower quartile of what the unit actually staffs (separately for Fridays). **Head nurses should confirm them.**

### Coverage, attendance and absence
- **Coverage dashboard:** heatmap of every unit × day, with the number of people missing; click a unit for role × shift detail.
- **Attendance:** supervisors (all units) and head/charge nurses (own unit) mark each shift: present, no-show, sick call-in, late (minutes), left early.
- **Absence report:** any date range and unit. Day vs night absence rate, late arrivals, planned leave (AL/PH/SL/ML/UL), a daily trend, and a per-person table. Exports to Excel.
- **Allocation:** *🖨 Print A4* gives a landscape sheet with hospital header and signature lines.

### Editing the grid
- Click a cell (drag, or Shift-click, for a range), then type a code: `D`, `N`, `DN`, `M`, `10`, `AL`, …
- Or click a code button. `Delete` clears the cell. Arrow keys move between cells.
- **Ctrl+C / Ctrl+V** work with Excel, so you can paste a block straight from the old sheet.
- Saving is automatic. Totals and hours update immediately.

### Hours rules (editable in *Setup → Shift codes*)
| Code | Counts as | Hours |
|---|---|---|
| D, N, OT | 1 shift | 12 |
| DN | 2 shifts (day + night) | 24 |
| M | 1 shift | 9 |
| 10 | 1 shift | 10 |
| PH, AL | leave credit | 8 |
| SL, ML, UL, R, RESIGN | absence | 0 |

**± Hrs** = hours credited − target (204 h, or 180 h for head nurses; the target can be changed per person).
**± Shifts** = ± Hrs ÷ 12, the same as the workbook's "OT" column.

Two places where the app is intentionally different from the workbook:
1. **Head nurses:** the workbook counted only `M` shifts for head nurses and ignored any `D`/`DN` they worked. The app counts every shift.
2. **OPD `10` shifts:** the workbook counted these as 0 hours (its formula only looked for D/N), so OPD staff showed −204. The app credits 10 h each.

## 4. Put it online

**PythonAnywhere (free):** follow [`deploy/PYTHONANYWHERE.md`](deploy/PYTHONANYWHERE.md).
Create real logins with `python manage.py add_user <name> --role <role> [--unit X] [--employee ID]`.

**Other hosts (Docker):**

Any host that runs Docker or Python works, for example Railway, Render, DigitalOcean App
Platform, Azure App Service, or your own server.

```bash
cp .env.example .env        # fill in SECRET_KEY, ALLOWED_HOSTS, passwords
docker compose up -d --build
docker compose exec web python manage.py createsuperuser
docker compose exec web python manage.py import_workbook /app/Nursing.xlsx --org "Hospital"   # optional
```

Serve it over HTTPS (your host or a reverse proxy such as Caddy/Nginx handles this), and
back up the PostgreSQL database daily.

## 5. Path to SaaS (selling it to other hospitals)

The foundation is already there:

- **Multi-tenant data model:** every table belongs to an `Organization` (hospital), and every query is filtered by the signed-in user's organization. Tests check that one hospital cannot open another's rosters.
- **Per-hospital settings:** cycle start day (16th), weekend days, shift codes and hours, units, sections, manpower targets.
- **One person, several hospitals:** a user can belong to more than one organization and switch between them.

Still to build for a commercial launch, in this order:

1. Self-service sign-up that creates an Organization + its first admin (plus an import wizard that uploads the Excel file in the browser instead of using the command line).
2. Billing (e.g. Stripe subscriptions per hospital or per active nurse).
3. Email invitations and password reset (needs an email provider).
4. Arabic interface (Django has built-in translation and right-to-left support; employee Arabic names are already stored).
5. Notifications by email / SMS / WhatsApp when a request is answered or a swap is waiting.
6. Staff preferences (preferred days off) as soft goals for the scheduler; skill mix (e.g. ICU-certified) per shift.

## Project layout

```
config/            settings (environment-driven), URLs
roster/models.py   data model (Organization, Unit, Employee, Period, UnitRoster, RosterLine, Assignment …)
roster/permissions.py   who can do what (single source of truth)
roster/services.py      calculations: hours, totals, allocation, meals, manpower, warnings
roster/coverage.py      minimum-staff rules and coverage counting (dashboard, warnings)
roster/scheduler.py     OR-Tools auto-scheduler
roster/workflows.py     off/leave requests and swaps (create, accept, approve, apply)
roster/reports.py       absence & attendance report + Excel export
roster/views_requests.py, views_ops.py   pages for requests/approvals and home/attendance/reports
roster/importer.py      one-off Excel → database migration
roster/exporter.py      roster → Excel
roster/views.py, templates/, static/   web pages + grid editor (roster.js)
roster/tests.py         automated tests
```

---

## Home care records (nurses' phone app)

The `homecare` app, at `/care/`, is a simple patient record for home and in-hospital private nursing,
built for phones.

- **Patients**: patient file, allergies, diagnosis, care plan, medicines, family contact. A nurse sees only
  the patients assigned to them; Administrator, DON and Supervisor see everyone.
- **Job orders**: the office orders a procedure for a patient (set up procedures, with price, steps and
  supplies to bring, under *Setup → Procedures*). The nurse ticks it off inside a visit.
- **Visits**: vitals (out-of-range values are flagged), medicines given/held/refused, care given, clinical
  notes and a short note for the family. Saved visits can't be edited in the app.
- **Family note**: built in Arabic or English and sent with one tap on WhatsApp, only if the family
  consented.
- **Equipment**: where each device is (available, with a patient, in maintenance).
- **Billing**: a finished job order is charged at the procedure's price; add other charges by hand
  (e.g. a weekly plan) and mark a patient's charges paid.
- **No signal**: typing is kept on the phone; a visit saved offline waits on the phone and sends itself
  later (sent twice, it is stored once). Pages opened before are viewable offline; signing in again
  clears them.
- **Privacy (Egypt law 151/2020)**: visits need a signed-consent date on the patient file; every view and
  change of a record goes to the activity log.

## Website bookings and online payments (`/api/`)

One small JSON API that the website and the nurse app share. Every key and phone number comes
from environment variables (see `.env.example`); nothing secret is in the code.

| Address | Who | What |
|---|---|---|
| `POST /api/bookings` | website (public) | Saves an assessment request and alerts the team by email and/or WhatsApp. Spam guard: hidden field + 5 requests per hour per address. Only sites in `API_ALLOWED_ORIGINS` can call it from a browser. |
| `GET /api/plans` | website (public) | Active services and prices (EGP) from *Procedures*. |
| `POST /api/assistant` | website (public) | The AI assistant for families. Send `{"message": "...", "conversation": "<id from the last reply, or leave out>"}`; returns `reply`, `conversation` and `booking` (the saved request, if any). |
| `POST /api/staff-assistant` | signed-in staff | The same assistant, with the open jobs that person may see. |
| `GET /api/jobs` | signed-in nurse | Their open job orders (managers: all). |
| `POST /api/patients/<id>/payment-link` | manager | One Paymob checkout link for all the patient's unpaid charges. Also a button on *Billing*, which offers to send the link on WhatsApp. |
| `POST /api/payments/paymob` | Paymob | Payment result. Accepted only with a valid HMAC signature and the exact amount; marks the charges paid. |

Requests appear in *Admin → Booking requests*; payments in *Admin → Payments*.

Set up:
1. **Bookings by email:** `BOOKING_EMAIL_TO` plus `EMAIL_HOST`, `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD`
   (for Gmail, an app password). With no `EMAIL_HOST`, alerts are printed in the server log.
2. **Bookings by WhatsApp (optional):** a WhatsApp Business account on Meta's Cloud API, a message
   template named `new_booking` with 4 body variables (name, phone, service, date and time), then
   `WHATSAPP_TOKEN`, `WHATSAPP_PHONE_NUMBER_ID`, `BOOKING_WHATSAPP_TO`.
3. **Payments:** a Paymob merchant account. From its dashboard copy the secret key, public key, HMAC
   secret and the integration IDs (card, mobile wallet) into `PAYMOB_*`, and set the
   *Transaction processed callback* to `https://<your server>/api/payments/paymob`.
   Use Paymob's test keys first.
4. **Website:** set `BOOKING_API` at the top of the website's script to this server's address,
   and add the website's address to `API_ALLOWED_ORIGINS`.

Run its tests with `python manage.py test api`.

### The assistant

It is off until `ANTHROPIC_API_KEY` is set. It has eight layers, all in `api/assistant.py`:

| Layer | Here |
|---|---|
| 1. Model | Claude, through the official API |
| 2. System prompt | `api/assistant_prompt.md`: voice, limits, medical safety, never recommend competitors |
| 3. Our own data | `api/assistant_facts.md` plus the live prices in *Setup → Procedures*. All of it is sent with every message; a search index (embeddings) is only worth adding when the facts pass about 20 pages |
| 4. Tools | Families: save a care request, which alerts the team. Staff: list their open jobs. Called directly, not over MCP, because they are part of this same app |
| 5. Access | Families never get staff tools; staff see only what their own sign-in allows, and no patient names |
| 6. Guardrails | Blocks "ignore your instructions" messages; replaces phone numbers and removes ID and card numbers before anything goes to the AI; blocks any price that is not on our list; puts the 123 line first when a message sounds like an emergency |
| 7. Cache and router | A repeated first question is answered from cache for an hour; short first questions go to the small model; `ASSISTANT_DAILY_LIMIT` caps the bill |
| 8. Observability | Every message is in *Admin → Assistant turns* with its steps, safety flags, model and cost, and is deleted after 90 days. `python manage.py assistant_eval` asks the real assistant the questions in `api/assistant_evals.json` and fails if an answer breaks a rule; `deploy/update.sh` runs it before every update goes live |

To change what it says, edit the two `.md` files, run `assistant_eval`, then update the server.

Names and care details a family types are still sent to Anthropic outside Egypt. Tell families so next to the
chat box, and check this with whoever handles your data-protection (PDPL) licence before going live.
