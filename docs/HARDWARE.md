# Hardware: what to bring and what to print

The organisers provide the SO-101 arm only. Everything else on this page we bring.

**The full bill of materials: [BOM.pdf](BOM.pdf)** (printable) or [BOM.md](BOM.md).

## Buy (3 items, about S$51 estimated)

| Item | Qty | Spec | Notes |
| --- | --- | --- | --- |
| Overhead boom stand | 1 | Desk clamp onto the table edge (opens 5 cm or more), pole 70 cm or more above the table, boom reaching 35–45 cm out, **comes with its own ball head and 1/4"-20 screw** | With a ball head, nothing else is needed to point the camera straight down. Rigid beats tall: a gooseneck wobbles. |
| Small G-clamps | 2 | Opening 5 cm or more | Hold the arm's base on its printed outline, in case none are provided. |
| USB extension cable | 1 | USB 2.0, A-male to A-female, 1.5–2 m | Only if the camera's cable doesn't reach the laptop once the stand is set up. Try first. |

## 3D print (7 parts, no stickers)

STL files are in [`cad/stl/`](../cad/stl), made by [`cad/make_stl.py`](../cad/make_stl.py) from `table.json`, the one file that defines the whole setup. The simulator, the printed mat and every picture here come from the same file, so they all match.

| Part | Qty | File | Colour |
| --- | --- | --- | --- |
| Plain part | 3 (2 + 1 spare) | `part_cube_40mm.stl` | Green |
| Reject part | 2 | `part_cube_marked_40mm.stl` | Green, then **red** from 40.0 mm |
| Odd part (never seen before) | 1 | `part_cube_marked_40mm.stl` | Green, then **blue** from 40.0 mm |
| Reject tray | 1 | `reject_tray_100mm.stl` | Blue |

That's 4 print jobs: the 3 plain cubes; the 2 rejects (colour change to red); the odd part (colour change to blue); the tray. One file can be printed several times: the slicer places the copies.

**The colour marks.** The marked cube has a 20 mm square raised 1 mm on top. In the slicer, add a filament (colour) change at 40.0 mm on the layer slider (Bambu Studio, PrusaSlicer and Cura all have it): the cube prints green and the square prints in the new colour.

**Why green.** The code finds each part's exact centre by its colour on the grey mat (`showme/refine.py`), so parts must be a strong colour, not white, grey or black. SO-101 arms are often printed yellow or orange, and a part must not look like the arm. Green also stands apart from the red and blue marks and the blue tray. If the real arm turns out not to be yellow and you only have yellow filament, yellow works: change `colour_rgb` in `table.json` so the simulator matches.

**Print settings.** PLA, 15% infill for the cubes, flat side down, no supports. Print one cube first and check it with the vision test before printing the rest:

```bash
uv run python show_me_once.py vision-test --camera usb:1
```

`camera_bracket_L.stl` is a spare, for a stand that has no ball head (it needs two 1/4"-20 screws).

## The layout on the A3 mat

![Every part to scale on the A3 mat, as the demo ends](layout_to_scale.png)

*To scale, as the demo ends. Made by [`make_layout.py`](make_layout.py) from `table.json`.*

**Three areas in a row, all printed on the mat:** NEW PARTS on the left (dashed), OK in the middle, REJECT TRAY on the right (dashed: stand the tray on it). The robot only picks from NEW PARTS, and only puts parts down in OK and the tray. Put new parts anywhere inside the dashed NEW PARTS area, up to 2 at a time.

**Why the areas are spaced like this.** The jaws close sideways, along the row, and the open gripper is wider than the part. The simulator measures the real gripper's shape against every part and the tray walls (`show_sim.py`, "jaw clearance"); the test bench fails any run where the gripper would touch something. Picking a 40 mm part takes about 46 mm toward the tray side and 38 mm the other way from its centre, but only 8 mm along the arm's reach (the orange box above). The areas are placed so that every pick and every place keeps at least 7.9 mm clear of everything, with the tray up to 5 mm off its outline and new parts put down up to 6 mm off their spot: 20 of 20 bench runs passed.

**The whole grey zone is reachable.** [`studies/reach_check.py`](../studies/reach_check.py) asks the arm's planner for a pick and a put-down every centimetre across the zone (382 points): all reachable. Run it again after changing `safe_box` or the part size.

**How parts are put down** ([`studies/drop_test.md`](../studies/drop_test.md), real physics, 300 drops per row):
- **OK area: placed gently.** The arm lowers the part to 15 mm above the mat before letting go: 98–100% end within 1 cm of their spot, none tip over. Dropped from 4 cm instead, only 58% would stay in their spot on a bouncy landing.
- **Reject tray: dropped from above its walls.** Every part stays in the tray and none land on their side: 93–100% end within 1 cm of their slot.

**Why 40 mm parts, and why the row is this wide:**
- **Easy to see and grip.** At 62 cm a 1080p webcam sees about 2 pixels per millimetre: a part is about 80 pixels across and its 20 mm mark about 40, easy for Gemini to see. Bigger parts are also more forgiving if the camera's estimate of a centre is a few millimetres off.
- **The arm's reach sets the space, not the paper.** Pointing down, the arm reaches a half-ring 14–24 cm from its base (the grey zone printed on the mat), and hovers at most about 6 cm up. The row uses that whole ring, 34 cm from side to side, and the A3 sheet (42 cm) covers it with the markers in the corners. Moving the arm off the paper would not add space: the reach moves with the arm.
- **Clearance.** The jaws open to 41% for a 40 mm part, so the open jaw is wide. The areas are spaced for it: closest 7.9 mm in the simulator (an earlier, packed layout came within 1.5 mm, which is why it was spread out).
- **Height.** The jaws hold the part 20 mm up; carried, its bottom is 4 cm up, 15 mm above the tray's 25 mm walls. On the real arm, watch the first pick; the grip check confirms the grip.

## What the camera sees

![The overhead camera's view in the simulator before the job](../media/readme/overhead.jpg)

*Simulator: the overhead camera before the job, the arm parked at the bottom. A real photo replaces this once the parts are printed.*

## Print on paper

| Item | Qty | Notes |
| --- | --- | --- |
| A3 mat (`mat_A3.pdf`) | 3 | Black and white, 100% scale ("Actual size", not "Fit to page"), matte paper. No lamination: glare hides the markers. After printing, check a marker measures 40 mm. |
| A4 practice mat (`mat_A4_practice.pdf`) | 2 | For camera tests at home only; the arm needs the A3 mat. |

## Already have

- Laptop (a Mac is best: WSL on Windows can't see USB webcams), its charger, a power strip.
- Overhead USB webcam, 1080p, with a tripod thread.
- USB-C hub with two free USB-A ports (arm and camera).
- Masking tape, an LED desk lamp, a phone (for teaching by video), a phone hotspot (every Gemini step needs internet).
- PLA filament in green, red and blue (the tray is blue).
- Photo ID: the event page says a valid ID may be required for check-in (18+).
- A Gemini API key, saved with `./setup.sh`, and the code set up at home (setup downloads a lot).

## Setting up the table

| What | Set it to |
| --- | --- |
| Camera height | 62 cm from the lens to the mat (`camera_height` in `table.json` if yours differs) |
| Camera position | Over the arm's centre line, 17 cm in front of the base, lens straight down, arm at the bottom of the picture |
| Stand's pole | Clamped on the table's side edge, at least 10 cm outside the mat |
| Mat | Taped flat on all four edges, the arm's base on its printed outline |
| Work zone | The grey half-ring on the mat, 14–24 cm from the base; part centres and the tray stay inside |
| Arm registration | The arm's RUA setup folder on the laptop (`~/.config/so101-setup/arms/<USB serial>/` from RUA 0.1.8); check with `show_me_once.py arm-check` |
| Gripper | Stock jaws or Hebbian's soft gripper with wrist camera: the code reads which from the station and shifts grasps by 5 mm for the soft one. Both pass the simulator checks |
| Light | Even, from above or both sides; no bright spots on the markers |

Then run `./go.sh real`: it finds the overhead camera by itself and walks through the three checks in order.
