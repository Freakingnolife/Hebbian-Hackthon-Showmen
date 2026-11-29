# Hardware BOM

Buy 3 items, about S$51 (estimated) | 3D print 7 parts | print 5 mats on paper | the organisers provide the SO-101 arm. STL files in cad/stl; sizes from table.json. 26 Nov 2026.

| Group | Item | Qty | Get it | Spec | Est. cost (S$) | Why it matters | Notes |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Camera | Overhead webcam (your Logitech C929) | 1 | Have | 1080p USB webcam with a tripod thread on its clip |  | Gemini's eyes: reads the mat's 4 markers and finds the parts | C929 is not on Logitech's official spec pages, so it is probably a C920-class model. Check the model number (M/N) on its cable tag. |
| Camera | Overhead boom stand | 1 | Buy | Desk clamp straight onto the table edge (opens to at least 5 cm); pole at least 70 cm above the tabletop; boom reaching 35–45 cm out; comes with its own ball head and 1/4"-20 screw | 35 | Holds the camera still and straight down, with the pole outside the arm's reach | Pick one sold with a ball head: then nothing else is needed to point the camera down. Rigid beats tall: a gooseneck wobbles. Shopee and Lazada have overhead phone/camera stands. |
| Camera | USB extension cable | 1 | Buy | USB 2.0, A-male to A-female, 1.5–2 m | 6 | The camera's own cable runs up the boom and may not reach the laptop | Buy only if the camera's cable doesn't reach the Mac once the stand is set up. Try first. |
| Camera | Laptop webcam | 1 | Have | Built in |  | Tracks your hand in mirror mode |  |
| Camera | Laptop to drive the arm and overhead camera | 1 | Have | Mac recommended |  | The RUA station talks to the arm and reads the overhead camera | On Windows, WSL can't see a USB webcam without rebuilding its kernel, so plan to plug the arm and camera into the Mac on the day. |
| Mat | A3 mat print | 3 | Print (paper) | mat_A3.pdf, black and white, 100% scale ("Actual size"), not "Fit to page". 80 gsm OK, 120–160 gsm matte better. No gloss, no lamination |  | Its 4 markers turn camera pixels into table positions | Print spares: a creased or marked mat throws the markers off, and paper is cheap. After printing, check a marker measures 40 mm. |
| Mat | Masking tape | 1 | Have | Matte, 18–24 mm |  | Holds the mat flat on the table, all four edges | Don't laminate the mat: glare hides the markers. |
| Mat | A4 practice mat print | 2 | Print (paper) | mat_A4_practice.pdf, black and white, 100% scale |  | Camera tests at home without an A3 printer | Camera tests only: the arm needs the A3 mat. |
| Parts | Plain part (cube) | 3 | 3D print | part_cube_40mm.stl. 40 mm, PLA, 15% infill, green (a strong colour, not yellow like many arms, not white, grey or black) |  | The code finds each part's exact centre by its colour on the grey mat; all sizes come from table.json | 2 for the demo + 1 spare. Print one first and run the vision test before printing the rest. |
| Parts | Reject tray | 1 | 3D print | reject_tray_100mm.stl. Inside 100 mm square, walls 25 mm high, blue |  | Stands on the dashed REJECT TRAY outline printed on the mat | Flat side down, no supports. |
| Parts | Odd part (blue mark) | 1 | 3D print | part_cube_marked_40mm.stl in green; colour change to BLUE at 40.0 mm prints the mark |  | The part the robot has never seen, so it asks "can you show me?" | In the slicer, add a colour change (filament change) at 40.0 mm. |
| Parts | Reject part (red mark) | 2 | 3D print | part_cube_marked_40mm.stl in green; colour change to RED at 40.0 mm prints the mark |  | Shown as rejects in the demo: "red marks go in the tray" | Print both in one job. |
| Parts | PLA filament | 3 | Have | Green for the cubes; red and blue for the marks (a few grams each); blue for the tray |  | Everything printed, nothing to stick on | Check you have green, red and blue. |
| Arm | SO-101 arm with power supply and USB cable | 1 | Provided at event | One per team |  | Driven through Hebbian's RUA station | Ask the organisers for the arm's RUA setup folder (setup.toml and calibration.json, named after its USB serial) for your laptop, and which gripper it has (stock or soft). show_me_once.py arm-check tells you if it's registered. |
| Arm | Small G-clamps | 2 | Buy | Opening 5 cm or more | 10 | Hold the arm's base on its printed outline | Bring them in case none are provided. Don't modify the organisers' arm. |
| Arm | USB-C to multi-USB-A hub (spare) | 1 | Have | At least 3 USB-A ports and USB-C power pass-through |  | The arm and the cameras all plug in by USB-A. The organisers give one hub per team; this is the spare | Check it has three free USB-A ports, and test at home that the overhead camera shows up through it. |

PDF: [BOM.pdf](BOM.pdf). Made by [make_bom.py](make_bom.py) from [BOM.csv](BOM.csv).
