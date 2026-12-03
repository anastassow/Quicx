import React from "react";
import { Audio } from "@remotion/media";
import { TransitionSeries } from "@remotion/transitions";
import { AbsoluteFill, staticFile, useVideoConfig } from "remotion";
import { C } from "./brand";
import { TL } from "./data";
import { Ambient, Finish } from "./parts/finish";
import { GridWipe } from "./parts/reactive";
import { Inside } from "./scenes/Inside";
import { Open, Problem, Title } from "./scenes/Intro";
import { Drone, Line, Rover } from "./scenes/Machines";
import { Close, Memory } from "./scenes/Outro";
import { Pages, Pool } from "./scenes/Pool";
import { Rules } from "./scenes/Rules";
import { Summary } from "./scenes/Summary";

const SCENES: Record<string, React.FC> = {
  open: Open,
  title: Title,
  problem: Problem,
  rules: Rules,
  rover: Rover,
  line: Line,
  drone: Drone,
  inside: Inside,
  pool: Pool,
  pages: Pages,
  memory: Memory,
  summary: Summary,
  close: Close,
};

export const TOTAL_SECONDS = (TL.main as { s: number }[]).reduce((a, b) => a + b.s, 0);

// scene lengths come from src/data/timeline.json, which score.py reads too, so
// every sound lands on its frame. Between the big scenes a wave of queue cells
// covers the cut; it overlays the cut and takes no time from either scene.
export const QuicxInTheField: React.FC = () => {
  const { fps } = useVideoConfig();
  const items: React.ReactNode[] = [];
  (TL.main as { id: string; s: number }[]).forEach((sc) => {
    const Scene = SCENES[sc.id];
    items.push(
      <TransitionSeries.Sequence key={sc.id} name={sc.id} durationInFrames={Math.round(sc.s * fps)} premountFor={fps}>
        <Scene />
      </TransitionSeries.Sequence>,
    );
    if ((TL.wipes_after as string[]).includes(sc.id)) {
      items.push(
        <TransitionSeries.Overlay key={`wipe-${sc.id}`} durationInFrames={TL.wipe} premountFor={fps}>
          <GridWipe />
        </TransitionSeries.Overlay>,
      );
    }
  });
  return (
    <AbsoluteFill style={{ backgroundColor: C.bg }}>
      <TransitionSeries>{items}</TransitionSeries>
      <Ambient />
      <Finish />
      <Audio src={staticFile("audio/main.wav")} />
    </AbsoluteFill>
  );
};

export const MUJOCO_SECONDS = (TL.mujoco as { s: number }[]).reduce((a, b) => a + b.s, 0);
