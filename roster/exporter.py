"""Export a unit roster back to Excel, laid out like the original sheet."""
import io

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from . import services


def roster_to_xlsx(roster):
    grid = services.roster_grid(roster)
    days = grid["days"]
    cmap = grid["codes"]
    wb = Workbook()
    ws = wb.active
    ws.title = roster.unit.code[:31]
    thin = Side(style="thin", color="B0B7C3")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    bold = Font(bold=True)
    center = Alignment(horizontal="center", vertical="center")
    weekend_fill = PatternFill("solid", fgColor="EDEFF3")

    ws["A1"] = f"Unit: {roster.unit.name}"
    ws["A1"].font = Font(bold=True, size=14)
    ws["H1"] = f"Period: {roster.period}"
    ws["Q1"] = f"Status: {roster.get_status_display()}"
    headers = ["No.", "Name", "ID"] + [d.strftime("%d") for d in days] + [
        "Shifts", "PH", "AL", "Hours ±", "D", "N", "DN", "OT (shifts)"]
    ws.append([])
    ws.append(headers)
    ws.append(["", "", ""] + [d.strftime("%a") for d in days])
    for c in range(1, len(headers) + 1):
        for r in (3, 4):
            cell = ws.cell(r, c)
            cell.font, cell.alignment, cell.border = bold, center, border
    weekend = roster.unit.org.weekend_set
    row = 5
    for s in grid["sections"]:
        if not s["lines"]:
            continue
        ws.cell(row, 2, s["section"].title).font = Font(bold=True, color="1F4E79")
        row += 1
        for n, l in enumerate(s["lines"], 1):
            st = l["stats"]
            vals = [n, l["name"], l["staff_no"]] + [l["cells"].get(d.isoformat(), "") for d in days] + [
                st["shifts"], st["counts"].get("PH", 0), st["counts"].get("AL", 0), st["balance"],
                st["counts"].get("D", 0), st["counts"].get("N", 0), st["counts"].get("DN", 0),
                st["balance_shifts"]]
            for c, v in enumerate(vals, 1):
                cell = ws.cell(row, c, v)
                cell.border = border
                if 4 <= c < 4 + len(days):
                    cell.alignment = center
                    sc = cmap.get(v)
                    if sc and sc.color.lower() != "#ffffff":
                        cell.fill = PatternFill("solid", fgColor=sc.color.lstrip("#").upper())
                    elif days[c - 4].weekday() in weekend:
                        cell.fill = weekend_fill
            row += 1
        for label, totals in (("Total Day", s["day_totals"]), ("Total Night", s["night_totals"])):
            ws.cell(row, 2, label).font = bold
            for i, v in enumerate(totals):
                ws.cell(row, 4 + i, v or None).alignment = center
            row += 1
        row += 1
    ws.cell(row + 1, 2, "Head Nurse Sign.")
    ws.cell(row + 1, 18, "DON Sign.")
    ws.column_dimensions["A"].width = 5
    ws.column_dimensions["B"].width = 28
    ws.column_dimensions["C"].width = 10
    for i in range(len(days)):
        ws.column_dimensions[get_column_letter(4 + i)].width = 4.5
    ws.freeze_panes = "D5"
    ws.page_setup.orientation = "landscape"
    ws.page_setup.fitToWidth = 1
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def meals_to_xlsx(org, date, data):
    wb = Workbook()
    ws = wb.active
    ws.title = "Meals"
    ws.append([f"{org.name} · Meals list"])
    ws["A1"].font = Font(bold=True, size=13)
    ws.append([date.strftime("%A %d %B %Y")])
    ws.append([])
    t = data["totals"]
    ws.append(["", "Day meals", "Night meals"])
    ws.append(["Nurses", t["nurse"]["day"], t["nurse"]["night"]])
    ws.append(["Nurse aids & other staff", t["aid"]["day"], t["aid"]["night"]])
    ws.append(["Total", t["all"]["day"], t["all"]["night"]])
    for r in (4, 7):
        for c in ws[r]:
            c.font = Font(bold=True)
    ws.append([])
    ws.append(["Unit", "Name", "ID", "Duty", "Level"])
    for c in ws[ws.max_row]:
        c.font = Font(bold=True)
    for r in data["rows"]:
        ws.append([r["unit"].name, r["name"] + (f" ({r['tag']})" if r["tag"] else ""), r["staff_no"], r["duty"],
                   "Nurse" if r["is_nurse"] else "Nurse aid"])
    for col, w in zip("ABCDE", (26, 30, 10, 8, 12)):
        ws.column_dimensions[col].width = w
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
