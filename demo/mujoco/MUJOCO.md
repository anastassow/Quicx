# MuJoCo in the Quicx demos

[MuJoCo](https://mujoco.org) is an open-source physics engine from Google DeepMind: rigid bodies, joints, contacts and actuators, stepped in time, plus an OpenGL renderer. The demos use MuJoCo 4.0.1 from Python (`pip install mujoco`). Everything below is in this folder; the numbers come from the code.

## The robots

Both come from [MuJoCo Menagerie](https://github.com/google-deepmind/mujoco_menagerie) (commit `eea4c74`, Apache-2.0), unchanged, in `menagerie/`.

| | Franka Emika Panda (`panda.xml`) | Skydio X2 (`x2.xml`) |
|---|---|---|
| bodies | 7 links, a hand, two fingers | one body on a free joint |
| actuators | 7 position servos (gains 2000 to 4500), a tendon for the gripper | 4 motors, each 0 to 13 N of thrust along its rotor site, with a yaw torque of 0.0201 N·m per N |
| mass | | 1.325 kg: hovering takes 3.25 N per rotor |
| used for | pushing corroded parts into a reject bin | a thermal survey of a solar farm |

Both are attached to a scene with `MjSpec` (`frame.attach_body(robot.body(...), prefix, "")`): the line attaches the Panda twice (`a0_`, `a1_`), the farm attaches the X2 once (`x2/`).

## The three scenes

**Field rover** (`scene.py`): an MJCF written in Python. 328 plants, each two meshes built from ellipsoids (24 shapes, turned at random). The rover is a mocap body moved along its path; its wheels turn with the distance driven. It does not need dynamics: its cameras are what matter.

**Inspection line** (`line_scene.py`): two belts, 22 parts per line (free bodies, recycled), cameras at the inspection station, a reject bin and a crate per line, two Pandas. `implicitfast` integration at 2 ms. The belt drive is the one modelled part: a part lying on a belt is set to belt speed along it every step. The push is physics: the closed gripper meets the part, contact forces move it, and it falls into the bin.

The Panda's joint targets come from damped least-squares inverse kinematics on a site between the fingertips: `dq = Jᵀ (J Jᵀ + λ² I)⁻¹ e` with λ = 0.05, the error clipped to 8 cm and 0.3 rad per step, plus a small pull toward a home pose in the null space. A push has four phases: down beside the part (0.3 s), across the belt with the part (0.38 s), up (0.24 s), back (0.33 s), tracking the part along the belt the whole time.

**Solar farm** (`drone_scene.py`): six rows of panel tables (a texture drawn in Python: 2 x 4 modules of 6 x 10 cells), inverters, a ground station with a mast, eleven hot cells (thin boxes in geom group 4, drawn only for the thermal camera), and the X2. 5 ms steps.

The X2 flies a lawnmower path, slower in the turns (sideways acceleration at most 3.5 m/s²). A geometric controller, every step:

1. position and velocity errors to a wanted force: `F = m (-Kp e_p - Kv e_v + a + g)`, Kp = (2.2, 2.2, 6.0), Kv = (2.6, 2.6, 4.0);
2. the force's direction and the wanted heading to a wanted attitude `R_d`; the thrust is `F` along the body's z axis;
3. the attitude error `e_R = ½ vee(R_dᵀ R − Rᵀ R_d)` and the body rates to torques;
4. thrust and torques to the four motors, through the inverse of a 4 x 4 matrix built from the X2's own rotor positions and yaw coefficients.

## Cameras and frames

- **Offscreen rendering**: `mujoco.Renderer(model, height, width)`, `update_scene(data, camera, scene_option)`, `render()`. Scenes set `<global offwidth="1920" offheight="1088"/>` so the films can render at 1080p.
- **Fast camera frames**: the dashboards' camera frames skip what the camera cannot see, with `MjvOption.geomgroup`. The rover's side cameras draw only the plant rows beside it (plants are in groups 1 to 4 by row pair), and the line's station cameras skip the Pandas' meshes (groups 2 and 3). That takes a line camera frame from 5 ms to 1.3 ms. Shadows are off for camera frames.
- **The thermal camera** is a camera on a mocap body that follows the drone and always points down (a gimbal). Its frame comes from MuJoCo's segmentation render (`enable_segmentation_rendering()`): each pixel is a geom id, each geom has a temperature (ground 31 °C, panels about 46, inverters about 61, hot cells about 77), plus 0.6 °C of sensor noise, mapped 20 to 90 °C onto 0 to 255. The detector counts pixels of at least 66 °C: 3 to 90 of them is a hotspot.
- **Overlays** (footprints, pins, the radio's range, thrust arrows) are extra geoms added to the scene after `update_scene`, with `mjv_initGeom` and `mjv_connector`.

## Recording and replay

With `--record DIR`, an act logs MuJoCo's state 30 times a second (`qpos`, mocap poses, and what the overlays need) into `states.npz`, in step with its dashboard video. `film.py` replays it: it sets the state again, calls `mj_forward` (no stepping) and renders through a cinematic camera. A film is the run itself, not a re-enactment.

`xray.py` makes MuJoCo's own views, as live simulations of the same scenes without the queues: contact points and forces (`mjVIS_CONTACTPOINT`, `mjVIS_CONTACTFORCE`) on the push, the X2's four thrusts as arrows from `data.ctrl`, the thermal pipeline step by step, the Panda's joint axes (`mjVIS_JOINT`), the X2 at hover.

## What went wrong on the way (and how it is avoided)

- **Spotlights darkened the attached Panda** (its links rendered black). The scenes use directional lights, and the camera's headlight lights the station frames.
- **More than 8 lights render black.** OpenGL's fixed limit counts the headlight too.
- **The Panda got stuck at its elbow limit** when its base stood 0.56 m from the belt: the far end of the push was at the edge of its reach. At 0.42 m it pushes 39 corroded parts out of 39 in a 150 s test.
- **The near clipping plane is relative to the model's extent.** In the farm (a 200 m ground plane) `znear = 0.05` is 3 m, so a camera 2.6 m from the drone saw nothing. Close shots set `model.vis.map.znear` lower.
- **Panda meshes are expensive** to draw: 5 ms per small camera frame with them, 1.3 ms without.
- **The centre-of-mass marker is sized by the extent**, so on the X2 it is a ball larger than the drone. The X2 views leave it off.

## Files

| | |
|---|---|
| `scene.py`, `line_scene.py`, `drone_scene.py` | the three scenes, their controllers and cameras |
| `run_demo.py`, `line.py`, `drone.py` | the acts: the simulation loop, the queues, the dashboard |
| `film.py` | replay a recorded run through cinematic cameras |
| `xray.py` | MuJoCo's own views of the machines |
| `menagerie/` | the Panda and X2 models, with their licences |
