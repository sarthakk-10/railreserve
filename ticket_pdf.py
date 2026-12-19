"""Build the authenticated e-ticket in memory. No files or payment credentials persist."""

from pathlib import Path
from fpdf import FPDF

FONTS = Path(__file__).resolve().parent / "static" / "assets" / "fonts"
BLUE = (20, 40, 75)


def render(t):
    pdf = FPDF()
    pdf.add_page()
    pdf.set_title("RailReserve | " + t["pnr_number"])
    pdf.add_font("Atkinson", fname=str(FONTS / "atkinson-400.ttf"))
    pdf.add_font("Station", fname=str(FONTS / "barlow-700.ttf"))
    pdf.set_margins(17, 12, 17)

    def line(text, size=12, heading=False, height=7):
        pdf.set_x(17)
        pdf.set_font("Station" if heading else "Atkinson", size=size)
        pdf.multi_cell(176, height, str(text), new_x="LMARGIN", new_y="NEXT")

    pdf.set_fill_color(*BLUE)
    pdf.rect(0, 0, 210, 39, style="F")
    pdf.set_fill_color(242, 194, 48)
    pdf.rect(0, 39, 210, 2, style="F")
    pdf.set_text_color(255, 255, 255)
    line("RailReserve   /   E-TICKET", 25, True, 12)
    line("PNR   " + t["pnr_number"] + "      |      " + t["ticket_status"].upper(), 15, True, 10)
    pdf.set_y(48)
    pdf.set_text_color(*BLUE)
    line(f"{t['train_number']}   {t['train_name']}", 20, True, 10)
    line(f"{t['journey_date']}    |    Class {t['class_code']}    |    {t['seats_booked']} traveller(s)")
    line(
        f"{t['source_code']}   {t['departure_time'][:5]}     to     {t['destination_code']}   {t['arrival_time'][:5]}   IST",
        17,
        True,
        10,
    )
    offset = f" (+{t['arrival_day']}d)" if t["arrival_day"] else ""
    line(
        f"{t['source_name']} to {t['destination_name']}{offset}    |    {t['duration']//60}h {t['duration']%60:02d}m",
        11,
    )
    pdf.ln(5)
    line("PASSENGERS", 15, True)
    for i, p in enumerate(t["people"], 1):
        place = (
            f"{p['coach_code']} / {p['berth_no']} / {p['kind']}"
            if p["coach_code"]
            else "Seat number unassigned"
        )
        if p.get("suffix"):
            place += f"    |    {p['id_type']} ****{p['suffix']}"
        line(f"{i}.  {p['full_name']}    |    {p['age']}    |    {p['gender']}    |    {place}", 11)
    if not t["people"]:
        line("Booked by " + t["passenger_name"] + ".")
    pdf.ln(6)
    line(f"Total   INR {t['total_fare']:,.2f}", 17, True, 10)
    line(f"Payment   {t['payment_mode'] or 'No record'}   |   {t['payment_status'] or 'No record'}")
    pdf.ln(6)
    line("RailReserve simulated reservation. Not valid for railway travel.", 12, True)
    line("Check My bookings for the latest ticket status.", 10)
    return bytes(pdf.output())
