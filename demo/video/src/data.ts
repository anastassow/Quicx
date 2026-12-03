// Every number the video shows, read from the runs in demo/mujoco/runs by
// prepare.py, and the timing shared with score.py. Nothing here is typed by hand.
import runs from "./data/runs.json";
import timeline from "./data/timeline.json";

// eslint-disable-next-line @typescript-eslint/no-explicit-any
export const D = runs as any;
// eslint-disable-next-line @typescript-eslint/no-explicit-any
export const TL = timeline as any;
