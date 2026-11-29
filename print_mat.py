"""Make the printable mats for Show me once: mat_A3.pdf (and mat_A3_preview.png) for the arm,
and mat_A4_practice.pdf for camera tests at home on A4 paper (vision-test --practice-mat).

    uv run python print_mat.py

Print it at 100% / "actual size" on A3 matte paper (black and white is fine), check the
10 cm bar, tape it flat, and stand the arm's base on the printed outline. Everything is drawn
from table.json, the same layout the simulator and the code use, so nothing needs
measuring.
"""

from pathlib import Path

import cv2
from PIL import Image, ImageDraw, ImageFont

from showme.table import aruco_dictionary, load_table, work_zone_polygon, zone_half

HERE = Path(__file__).resolve().parent
PRACTICE_TABLE = HERE / "table_a4_practice.json"
DPI = 300
INK, QUIET, ZONE, ZONE_FILL = (0, 0, 0), (110, 110, 110), (60, 60, 60), (238, 238, 238)  # greys only


def render_mat(dpi: int = DPI, table: dict | None = None) -> Image.Image:
    """The mat as an image. The simulator textures its mat with this same picture.
    A table whose mat says "practice" (table_a4_practice.json) gets the A4 practice mat:
    no arm outline, and the title and the 10 cm bar at the top between the markers."""
    table = table or load_table()
    mat = table["mat"]
    practice = bool(mat.get("practice"))
    width_mm, height_mm = mat["paper_mm"]
    w, h = round(width_mm / 25.4 * dpi), round(height_mm / 25.4 * dpi)
    x0, x1 = mat["paper_x"]
    half_y = width_mm / 2000
    px_per_m = w / (2 * half_y)

    def at(x: float, y: float) -> tuple[float, float]:
        """Table position (m) -> pixel: the arm at the bottom edge, its left on the left."""
        return (half_y - y) * px_per_m, (x1 - x) / (x1 - x0) * h

    def mm(v: float) -> int:
        return round(v / 25.4 * dpi)

    img = Image.new("RGB", (w, h), "white")
    d = ImageDraw.Draw(img)
    font = ImageFont.load_default(size=mm(4.2))
    small = ImageFont.load_default(size=mm(3.2))
    big = ImageFont.load_default(size=mm(6))

    # work zone: where the cube and the tray must be
    zone = table["safe_box"]
    outline = [at(x, y) for x, y in work_zone_polygon(table)]  # the box cut to the arm's reach
    d.polygon(outline, fill=ZONE_FILL, outline=ZONE, width=mm(0.8))
    # Labels go where nothing else is printed: the title in the gap under the zone's top
    # edge (between the OK area and the tray), the reach note under the zone's inner arc.
    top = min(p[1] for p in outline)
    u, _ = at(zone["x"][1], -0.005)
    d.text((u, top + mm(3)), "PRACTICE AREA" if practice else "WORK ZONE", fill=ZONE, font=font, anchor="mt")
    # OK area: where good parts go in the sorting job
    ok = table["ok_zone"]
    hx, hy = zone_half(ok)
    o0 = at(ok["xy"][0] + hx, ok["xy"][1] + hy)
    o1 = at(ok["xy"][0] - hx, ok["xy"][1] - hy)
    d.rectangle([o0, o1], fill="white", outline=INK, width=mm(1.0))
    d.text(((o0[0] + o1[0]) / 2, (o0[1] + o1[1]) / 2), "OK", fill=INK, font=big, anchor="mm")

    # new parts: where parts are put down for the robot to pick (dashed: nothing ends up here)
    if "new_zone" in table:
        nz = table["new_zone"]
        hx, hy = zone_half(nz)
        (a, b), (c, e) = at(nz["xy"][0] + hx, nz["xy"][1] + hy), at(nz["xy"][0] - hx, nz["xy"][1] - hy)
        dash, gap = mm(3), mm(2)
        for x in range(round(a), round(c), dash + gap):
            d.line([(x, b), (min(x + dash, c), b)], fill=INK, width=mm(0.6))
            d.line([(x, e), (min(x + dash, c), e)], fill=INK, width=mm(0.6))
        for y in range(round(b), round(e), dash + gap):
            d.line([(a, y), (a, min(y + dash, e))], fill=INK, width=mm(0.6))
            d.line([(c, y), (c, min(y + dash, e))], fill=INK, width=mm(0.6))
        d.text(((a + c) / 2, (b + e) / 2), "NEW PARTS", fill=QUIET, font=font, anchor="mm")

    # the reject tray's place: put the tray on this outline
    if "tray" in table:
        tr = table["tray"]
        half = tr["inner"] / 2 + tr["wall"]
        (a, b), (c, e) = at(tr["xy"][0] + half, tr["xy"][1] + half), at(tr["xy"][0] - half, tr["xy"][1] - half)
        dash, gap = mm(3), mm(2)
        for x in range(round(a), round(c), dash + gap):
            d.line([(x, b), (min(x + dash, c), b)], fill=INK, width=mm(0.6))
            d.line([(x, e), (min(x + dash, c), e)], fill=INK, width=mm(0.6))
        for y in range(round(b), round(e), dash + gap):
            d.line([(a, y), (a, min(y + dash, e))], fill=INK, width=mm(0.6))
            d.line([(c, y), (c, min(y + dash, e))], fill=INK, width=mm(0.6))
        d.text(((a + c) / 2, (b + e) / 2), "REJECT TRAY", fill=QUIET, font=font, anchor="mm")

    # The reach note goes under everything printed in the zone (the areas can reach past
    # the grey: only part centres must stay inside it).
    lows = [zone["x"][0], *(zone.get("reach_r", [])[:1])]
    for key in ("ok_zone", "new_zone"):
        if key in table:
            lows.append(table[key]["xy"][0] - zone_half(table[key])[0])
    if "tray" in table:
        lows.append(table["tray"]["xy"][0] - table["tray"]["inner"] / 2 - table["tray"]["wall"])
    u, v = at(min(lows), 0.0)
    if practice:
        d.text((u, v + mm(3)), "Put test objects here", fill=QUIET, font=small, anchor="mt")
    elif "reach_r" in zone:
        r0, r1 = zone["reach_r"]
        d.text((u, v + mm(3)),
               f"Part centres stay in the grey zone: pointing down, the arm reaches "
               f"{r0 * 100:.0f}-{r1 * 100:.0f} cm from its base",
               fill=QUIET, font=small, anchor="mt")

    if not practice:
        _draw_base(d, at, mm, mat, font)

    # the 4 ArUco markers the camera finds (black and white; IDs 0-3)
    side = round(table["markers"]["size"] * px_per_m)
    for mid, (x, y) in table["markers"]["centres"].items():
        marker = cv2.aruco.generateImageMarker(aruco_dictionary(table), int(mid), side)
        u, v = at(x, y)
        img.paste(Image.fromarray(marker).convert("RGB"), (round(u - side / 2), round(v - side / 2)))
        d.text((u - side / 2, v + side / 2 + mm(1.5)), f"marker {mid}: keep visible, keep flat", fill=QUIET, font=small)

    # title and print check
    if practice:
        d.text((w / 2, mm(8)), "Show me once: A4 practice mat", fill=INK, font=big, anchor="mt")
        d.text((w / 2, mm(17)), "Camera tests only. The arm needs the A3 mat.", fill=QUIET, font=small, anchor="mt")
        bar_x, bar_y = w / 2 - mm(50), mm(24)
    else:
        d.text((mm(12), h - mm(30)), "Show me once: A3 mat", fill=INK, font=big)
        d.text((mm(12), h - mm(20)), "Mount the overhead camera so the arm is", fill=QUIET, font=small)
        d.text((mm(12), h - mm(15)), "at the BOTTOM of the camera image.", fill=QUIET, font=small)
        bar_x, bar_y = w - mm(12) - mm(100), h - mm(28)
    d.rectangle([bar_x, bar_y, bar_x + mm(100), bar_y + mm(3)], fill=INK)
    for k in range(11):
        d.line([(bar_x + mm(10 * k), bar_y + mm(3)), (bar_x + mm(10 * k), bar_y + mm(5))], fill=INK, width=mm(0.3))
    d.text((bar_x, bar_y + mm(6)), "Print at 100% (actual size): this bar must be 10 cm", fill=QUIET, font=small)

    return img


def _draw_base(d, at, mm, mat, font) -> None:
    """The arm's base outline, its turning axis and a "forward" arrow (A3 mat only)."""
    base = mat["base_outline"]
    b0, b1 = at(base["x"][1], base["y"][1]), at(base["x"][0], base["y"][0])
    for i in range(0, round(b1[0] - b0[0]), mm(6)):  # dashed outline
        d.line([(b0[0] + i, b0[1]), (min(b0[0] + i + mm(3), b1[0]), b0[1])], fill=INK, width=mm(0.6))
        d.line([(b0[0] + i, b1[1]), (min(b0[0] + i + mm(3), b1[0]), b1[1])], fill=INK, width=mm(0.6))
    for i in range(0, round(b1[1] - b0[1]), mm(6)):
        d.line([(b0[0], b0[1] + i), (b0[0], min(b0[1] + i + mm(3), b1[1]))], fill=INK, width=mm(0.6))
        d.line([(b1[0], b0[1] + i), (b1[0], min(b0[1] + i + mm(3), b1[1]))], fill=INK, width=mm(0.6))
    d.text((b1[0] + mm(4), b0[1] + mm(2)), "ARM BASE: stand the base on this outline,", fill=INK, font=font)
    d.text((b1[0] + mm(4), b0[1] + mm(8)), "front edge on the top line, centred", fill=INK, font=font)
    cx, cy = at(*mat["pan_axis"])
    d.line([(cx - mm(5), cy), (cx + mm(5), cy)], fill=INK, width=mm(0.4))
    d.line([(cx, cy - mm(5)), (cx, cy + mm(5))], fill=INK, width=mm(0.4))
    fx, fy = at(base["x"][1] + 0.025, 0.0)  # "forward" arrow
    d.line([(fx, fy + mm(12)), (fx, fy)], fill=INK, width=mm(0.6))
    d.polygon([(fx, fy - mm(2)), (fx - mm(2.5), fy + mm(3)), (fx + mm(2.5), fy + mm(3))], fill=INK)


def main() -> None:
    img = render_mat()
    w, h = img.size
    img.save(HERE / "mat_A3.pdf", "PDF", resolution=DPI)
    img.resize((w // 6, h // 6)).save(HERE / "mat_A3_preview.png")
    practice = render_mat(table=load_table(PRACTICE_TABLE))
    practice.save(HERE / "mat_A4_practice.pdf", "PDF", resolution=DPI)
    print("Saved mat_A3.pdf (print at 100%), mat_A3_preview.png and mat_A4_practice.pdf (A4, camera tests only)")


if __name__ == "__main__":
    main()
