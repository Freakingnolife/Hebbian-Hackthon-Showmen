"""Where each SO-101 gripper's fixed finger sits relative to RUA's tool point (no simulator needed).

    uv run python studies/gripper_geometry.py

RUA aims the tool point (gripper_frame_link). On the stock jaws that point is on the fixed
jaw's inner face; on Hebbian's soft (TPU) gripper with the wrist camera it is midway between
the fingers. Our grasps are measured from the fixed jaw, so table.json keeps each gripper's
fixed_jaw_from_tool. This measures it from the meshes RUA installs, near the tool point.
"""

import sys
from pathlib import Path

import mujoco
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from rua_sim.assets import URDFS, robot_urdf


def tool_origin(urdf: Path) -> np.ndarray:
    """The tool point in gripper_link's frame, from the URDF's gripper_frame_joint."""
    text = urdf.read_text()
    i = text.index('<child link="gripper_frame_link"')
    origin = text.rfind("<origin", 0, i)
    xyz = text[text.index('xyz="', origin) + 5:].split('"')[0]
    return np.array([float(v) for v in xyz.split()])


def main() -> None:
    for gripper in URDFS:
        urdf = robot_urdf(gripper)
        m = mujoco.MjSpec.from_file(str(urdf)).compile()
        d = mujoco.MjData(m)
        mujoco.mj_kinematics(m, d)
        body = m.body("gripper_link").id
        rot, pos, tool = d.xmat[body].reshape(3, 3), d.xpos[body], tool_origin(urdf)
        faces = []
        for g in range(m.ngeom):
            if m.geom_bodyid[g] != body or m.geom_type[g] != mujoco.mjtGeom.mjGEOM_MESH:
                continue
            mesh = m.geom_dataid[g]
            verts = m.mesh_vert[m.mesh_vertadr[mesh]:m.mesh_vertadr[mesh] + m.mesh_vertnum[mesh]]
            local = (d.geom_xpos[g] + verts @ d.geom_xmat[g].reshape(3, 3).T - pos) @ rot - tool
            local *= [-1, 1, -1]  # the tool frame is turned half a turn about y: +x toward the fixed finger
            near = local[(local[:, 2] > -0.012) & (local[:, 2] < 0.004) & (np.abs(local[:, 1]) < 0.012)]
            if len(near):
                faces.append(near[:, 0].min())
        print(f"{gripper:20s} fixed finger's inner face {min(faces) * 1000:4.1f} mm from the tool point")


if __name__ == "__main__":
    main()
