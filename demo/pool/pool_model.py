"""apool's page logic in Python, replayed from a test's recorded events.

The stats tell how many blocks and pages each block size has, not which block
sits in which page. This model follows src/alloc/apool.c step by step (the
same lists, the same order), so replaying the test's allocations and frees in
order puts every task in the page and slot apool gave it:

  - every page starts cold, handed out in address order (page 0 first)
  - a size allocates from the page at the head of its list; a new page goes to
    the head; a full page leaves the list and comes back to the head when one
    of its blocks is freed
  - inside a page: the most recently freed block first, else the next unused one
  - a page whose last block is freed goes to the head of the warm list; past
    `warm` warm pages, the coldest gives its memory back to the OS (purged)
  - a new page is the most recently freed warm page, else the next cold one

check() replays a recording and compares the model with the daemon's own stats
at every sample: pages and live blocks per block size.

    python3 demo/pool/pool_model.py demo/pool/runs/*.json
"""
import json
import sys

PAGE = 16384


class Page:
    __slots__ = ("i", "bs", "cap", "live", "bump", "free", "slots", "purged", "touched", "last_bs")

    def __init__(self, i):
        self.i = i
        self.bs = None          # block size while a size owns it
        self.cap = 0
        self.live = 0
        self.bump = 0           # slots handed out from the top so far
        self.free = []          # freed slots, the last one is reused first
        self.slots = {}         # slot -> task id
        self.purged = False
        self.touched = False    # ever backed by memory
        self.last_bs = None


class Model:
    def __init__(self, n_pages, warm):
        self.pages = [Page(i) for i in range(n_pages)]
        self.warm_n = warm
        self.cold = list(range(n_pages))      # head is index 0: address order
        self.warm = []                        # head is index 0: most recently freed
        self.lists = {}                       # block size -> page numbers, head first
        self.where = {}                       # task id -> (page, slot)
        self.level = {}                       # task id -> level
        self.reshapes = 0
        self.purges = 0

    # -- pages changing hands
    def _take(self, bs):
        if self.warm:
            pi = self.warm.pop(0)
        elif self.cold:
            pi = self.cold.pop(0)
        else:
            return None
        pg = self.pages[pi]
        pg.purged = False
        pg.touched = True
        if pg.last_bs is not None and pg.last_bs != bs:
            self.reshapes += 1
        pg.bs, pg.last_bs, pg.cap = bs, bs, PAGE // bs
        pg.live, pg.bump, pg.free, pg.slots = 0, 0, [], {}
        self.lists.setdefault(bs, []).insert(0, pi)
        return pi

    def _release(self, pg):
        lst = self.lists[pg.bs]
        if pg.i in lst:
            lst.remove(pg.i)
        pg.bs = None
        self.warm.insert(0, pg.i)
        if len(self.warm) > self.warm_n:
            coldest = self.warm.pop()
            self.pages[coldest].purged = True
            self.cold.insert(0, coldest)
            self.purges += 1

    # -- blocks
    def alloc(self, tid, bs, level):
        lst = self.lists.get(bs) or []
        pi = lst[0] if lst else self._take(bs)
        if pi is None:
            return None
        pg = self.pages[pi]
        slot = pg.free.pop() if pg.free else pg.bump
        if slot == pg.bump:
            pg.bump += 1
        pg.live += 1
        pg.slots[slot] = tid
        self.where[tid] = (pi, slot)
        self.level[tid] = level
        if pg.live == pg.cap:
            self.lists[bs].remove(pi)
        return pi, slot

    def free(self, tid):
        pi, slot = self.where.pop(tid)
        pg = self.pages[pi]
        was_full = pg.live == pg.cap
        del pg.slots[slot]
        pg.free.append(slot)
        pg.live -= 1
        if pg.live == 0:
            self._release(pg)
        elif was_full:
            self.lists[pg.bs].insert(0, pi)
        return pi, slot

    # -- what the stats would say
    def classes(self):
        out = {}
        for pg in self.pages:
            if pg.bs is not None:
                tot, live = out.get(pg.bs, (0, 0))
                out[pg.bs] = (tot + pg.cap, live + pg.live)
        return out


def ordered(events):
    """events in the order the daemon did them: an eviction frees its block before the new task takes one,
    and a task is freed only after it was taken (a worker can finish a task before its producer reads the OK)"""
    rank = {"evi": 0, "done": 0, "acc": 1, "ref": 2}
    acc_t = {e[2]: e[1] for e in events if e[0] == "acc"}

    def key(e):
        t = e[1]
        if e[0] in ("evi", "done") and acc_t.get(e[2], -1) >= t:
            return (acc_t[e[2]], 3)
        return (t, rank[e[0]])
    return sorted(events, key=key)


def replay(rec, on_event=None):
    m = Model(rec["task_pages"], rec["warm"])
    for e in ordered(rec["events"]):
        kind, t = e[0], e[1]
        if kind == "acc":
            where = m.alloc(e[2], e[5], e[4])
        elif kind in ("evi", "done"):
            where = m.free(e[2]) if e[2] in m.where else None
        else:
            where = None
        if on_event:
            on_event(m, e, where)
    return m


def _apply(m, e):
    if e[0] == "acc":
        m.alloc(e[2], e[5], e[4])
    elif e[0] in ("evi", "done") and e[2] in m.where:
        m.free(e[2])


def _state(m):
    return {bs: v for bs, v in m.classes().items() if v[0]}


def check(rec):
    """Every stats sample must be a state the model passes through, in order.

    Events carry the time their reply arrived, a little after apool acted, so
    the model is walked forward to each sample's state rather than to its
    time. Returns (samples matched, samples, final state equal, first
    mismatch, model, sample times per event): the last lets a replay put each
    event at the sample that first showed it, in step with the stats."""
    evs = ordered(rec["events"])
    m = Model(rec["task_pages"], rec["warm"])
    k = 0
    agree = 0
    worst = None
    seen_at = [None] * len(evs)
    for sample in rec["timeline"]:
        t = sample[0]
        stats = {bs: (tot, live) for bs, tot, live in sample[6] if tot}
        j, probe = k, None
        # walk forward until the model shows what the daemon showed
        if _state(m) != stats:
            import copy
            probe = copy.deepcopy(m)
            while j < len(evs) and _state(probe) != stats:
                _apply(probe, evs[j])
                j += 1
        if _state(m) == stats or (probe is not None and _state(probe) == stats):
            agree += 1
            while k < j:
                _apply(m, evs[k])
                seen_at[k] = t
                k += 1
        elif worst is None:
            worst = (t, stats, _state(m))
    while k < len(evs):
        _apply(m, evs[k])
        k += 1
    last = {bs: (tot, live) for bs, tot, live in rec["timeline"][-1][6] if tot}
    return agree, len(rec["timeline"]), last == _state(m), worst, m, seen_at


if __name__ == "__main__":
    for path in sys.argv[1:]:
        if path.endswith("terminal.json"):
            continue
        rec = json.load(open(path))
        if "events" not in rec:
            continue
        agree, total, final_ok, worst, m, _ = check(rec)
        print(f"{rec['name']:<15s} samples agree {agree:4d}/{total:<4d}  final {'same' if final_ok else 'DIFFERENT'}"
              f"  reshapes {m.reshapes}  purges {m.purges}")
        if worst:
            print(f"   first difference at {worst[0]:.2f} s: stats {worst[1]} model {worst[2]}")
