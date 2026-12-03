// The two admission rules, played out on the same arrivals. This is the
// mechanism, step by step (quicx src/core/admission.c, RabbitMQ's x-overflow
// drop-head on a priority queue); it shows no measured numbers.

export type Item = { id: number; level: number };
export type Step = { queue: Item[]; lost: Item | null; entered: Item | null };

// a small deterministic generator, so every render is the same
const rand = (seed: number) => () => {
  seed = (seed * 1664525 + 1013904223) % 4294967296;
  return seed / 4294967296;
};

export const CAPACITY = 146;

const order = (q: Item[]) =>
  [...q].sort((a, b) => b.level - a.level || a.id - b.id); // most valuable first, oldest first

export const initialQueue = (): Item[] => {
  const r = rand(11);
  const q: Item[] = [];
  for (let i = 0; i < CAPACITY; i++) {
    const u = r();
    const level = u < 0.62 ? 2 + Math.floor(r() * 3) : u < 0.86 ? 5 + Math.floor(r() * 4) : 10 + Math.floor(r() * 4);
    q.push({ id: i, level });
  }
  return order(q);
};

export const ARRIVALS = [13, 12, 3, 13, 11, 2, 12, 13, 4, 12, 11, 13, 3, 12, 13, 12];

// Quicx, admission = value: evict the oldest task of the lowest level below the
// new one; when nothing waiting is less valuable, refuse the new one
export const quicxStep = (q: Item[], next: Item): Step => {
  const min = Math.min(...q.map((x) => x.level));
  if (next.level <= min) {
    return { queue: q, lost: next, entered: null };
  }
  const victims = q.filter((x) => x.level === min).sort((a, b) => a.id - b.id);
  const v = victims[0];
  return { queue: order([...q.filter((x) => x !== v), next]), lost: v, entered: next };
};

// RabbitMQ, x-max-length with overflow drop-head on a priority queue: add the
// new message, then drop the head, which is the highest priority waiting
export const dropHeadStep = (q: Item[], next: Item): Step => {
  const all = order([...q, next]);
  const head = all[0];
  return { queue: all.slice(1), lost: head, entered: next };
};

export const play = (step: (q: Item[], n: Item) => Step) => {
  const steps: Step[] = [{ queue: initialQueue(), lost: null, entered: null }];
  ARRIVALS.forEach((level, k) => {
    const prev = steps[steps.length - 1].queue;
    steps.push(step(prev, { id: 1000 + k, level }));
  });
  return steps;
};
