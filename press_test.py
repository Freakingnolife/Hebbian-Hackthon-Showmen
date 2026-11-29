import asyncio

from hebbian_rua import StationClient
from hebbian_rua.client.contract.station_api import ArmMode

from showme.skills import pointing_down

# Pretend panel: button name -> (x forward, y left) in metres. Button tops are 3.8 cm high.
BUTTONS = {"SELECT": (0.25, 0.075), "DOWN": (0.25, 0.025), "UP": (0.25, -0.025),
           "ENTER": (0.25, -0.075), "RESET": (0.195, 0.075)}
TOP, HOVER, PRESS = 0.038, 0.035, 0.008  # hover 3.5 cm above the top, push 8 mm below it
YAWS = [0, 90, -90, 180, 45, -45, 135, -135]  # gripper twist angles to try, in degrees


async def find_orientation(arm, x, y):
    """Ask the solver (without moving) which downward twist reaches BOTH heights exactly."""
    for yaw in YAWS:
        o = pointing_down(yaw)
        exact = True
        for z in (TOP + HOVER, TOP - PRESS):
            preview = await arm.preview_pose([x, y, z], o)
            if not getattr(getattr(preview, "outcome", None), "within_tolerance", False):
                exact = False
        if exact:
            return yaw, o
    return None, None


async def move(arm, xyz, o):
    r = await arm.move_to_pose(xyz, o, max_joint_speed=2.0)
    return r.completed and not r.was_limited  # "completed" alone is not proof it arrived


async def main():
    async with StationClient("http://127.0.0.1:8792") as station:
        name = await station.resolve_arm_name()  # the station's only arm
        if (await station.arm(name).state()).mode != ArmMode.holding:
            await station.arm(name).enable()
        async with station.holding_lease("press test") as lease:
            arm = lease.arm(name)
            for name, (x, y) in BUTTONS.items():
                yaw, o = await find_orientation(station.arm(name), x, y)
                if o is None:
                    print(f"{name:6} cannot be reached pointing straight down")
                    continue
                ok = (await move(arm, [x, y, TOP + HOVER], o)
                      and await move(arm, [x, y, TOP - PRESS], o)
                      and await move(arm, [x, y, TOP + HOVER], o))
                print(f"{name:6} twist {yaw:4} deg  press {'OK' if ok else 'MISSED'}")


asyncio.run(main())