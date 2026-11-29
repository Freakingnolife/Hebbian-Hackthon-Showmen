"""Draws docs/layout_to_scale.png: the A3 mat with every part at its real size, as the demo
ends (2 plain parts in the OK area; 2 rejects and the odd part in the tray), the new-parts
spots, and in orange the room the open gripper takes when it picks a new part.

    uv run python docs/make_layout.py

Everything comes from table.json and the simulator's tray size, so it stays true if they change.
"""

import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from print_mat import render_mat
from showme.table import load_table, new_part_spots, ok_slots, tray_slots

DPI = 60
JAW_REACH = (0.046, 0.038, 0.008)  # m from a part's centre when picking: toward -y, toward +y, along x
                                   # (measured in the simulator: show_sim.py jaw clearance)


def main() -> None:
    table = load_table()
    img = render_mat(DPI, table).convert("RGB")
    d = ImageDraw.Draw(img)
    mat = table["mat"]
    w_mm, h_mm = mat["paper_mm"]
    x0, x1 = mat["paper_x"]
    half_y = w_mm / 2000
    px_per_m = img.width / (2 * half_y)

    def at(x, y):
        return (half_y - y) * px_per_m, (x1 - x) / (x1 - x0) * img.height

    def square(x, y, half, fill=None, outline=None, width=1):
        (a, b), (c, e) = at(x + half, y + half), at(x - half, y - half)
        d.rectangle([a, b, c, e], fill=fill, outline=outline, width=width)

    parts = table["parts"]
    rgb = lambda c: tuple(round(v * 255) for v in c)
    cube, mark = table["block_height"] / 2, parts["mark_side"] / 2
    green, edge = rgb(parts["colour_rgb"]), "black"

    def part(x, y, m=None):
        square(x, y, cube, fill=green, outline=edge)
        if m:
            square(x, y, mark, fill=rgb(parts["mark_rgb"][m]))

    def free(x, y, label=""):
        (a, b), (c, e) = at(x + cube, y + cube), at(x - cube, y - cube)
        for i in range(int(a), int(c), 8):  # dotted outline
            d.line([(i, b), (min(i + 4, c), b)], fill="grey")
            d.line([(i, e), (min(i + 4, c), e)], fill="grey")
        for j in range(int(b), int(e), 8):
            d.line([(a, j), (a, min(j + 4, e))], fill="grey")
            d.line([(c, j), (c, min(j + 4, e))], fill="grey")
        if label:
            d.text(((a + c) / 2, (b + e) / 2), label, fill="grey", anchor="mm", font=ImageFont.load_default(size=13))

    tray_def = table["tray"]
    tray_box = {"xy": tray_def["xy"], "half_size": tray_def["inner"] / 2}
    square(*tray_def["xy"], tray_def["inner"] / 2 + tray_def["wall"], outline=rgb(parts["tray_rgb"]), width=4)
    tray = tray_slots(tray_box, table)
    for (x, y), m in zip(tray[:3], ("red", "red", "blue")):
        part(x, y, m)
    free(*tray[3], "free")
    ok = ok_slots(table)
    for x, y in ok[:2]:
        part(x, y)
    for x, y in ok[2:]:
        free(x, y, "free")
    for x, y in new_part_spots(table):
        free(x, y, "new part")
    x, y = new_part_spots(table)[0]  # the room the open gripper needs to pick here (orange)
    down, up, side = JAW_REACH
    (a, b), (c, e) = at(x + side, y + up), at(x - side, y - down)
    d.rectangle([a, b, c, e], outline=(230, 120, 0), width=3)
    d.text((a, e + 3), "gripper's room when picking", fill=(230, 120, 0), font=ImageFont.load_default(size=12))
    # The tray's own label on the mat sits under the parts in this drawing: name it below the tray.
    half = tray_def["inner"] / 2 + tray_def["wall"]
    u, v = at(tray_def["xy"][0] - half, tray_def["xy"][1])
    d.text((u, v + 4), "REJECT TRAY", fill=rgb(parts["tray_rgb"]), anchor="mt", font=ImageFont.load_default(size=14))
    # The caption goes on a strip under the paper, so it covers nothing printed on the mat.
    framed = Image.new("RGB", (img.width, img.height + 34), "white")
    framed.paste(img, (0, 0))
    img, d = framed, ImageDraw.Draw(framed)
    d.line([(0, img.height - 34), (img.width, img.height - 34)], fill="grey")
    font = ImageFont.load_default(size=16)
    d.text((10, img.height - 25), f"To scale: A3 mat {w_mm} x {h_mm} mm, parts {table['block_height'] * 1000:.0f} mm, "
           f"tray {(table['tray']['inner'] + 2 * table['tray']['wall']) * 1000:.0f} mm outside. "
           "End of the demo: 2 plain in OK, 2 red + 1 blue in the tray.", fill="black", font=font)
    out = Path(__file__).with_name("layout_to_scale.png")
    img.save(out)
    print(out)


if __name__ == "__main__":
    main()
