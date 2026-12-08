#!/usr/bin/env python3
"""
e2e_tests.py — end-to-end checks against a real quicxd.

    e2e_tests.py DAEMON [PORT]

Every test starts its own daemon and kills it afterwards. Each check prints
one line:  RESULT <test>/<check> PASS|FAIL <detail>

tests
  roundtrip   payloads of 0–1019 B arrive byte-exact (one block per task)
  oversize    a body over 1,024 B gets ERROR 0x03 and the connection closes
  refusal-N   a full queue answers ERROR 0x01 and the connection stays in sync
  liveness-N  after the queue is full, a NEW worker can still connect and drain
              every task (the control pool), for payloads of N bytes
  stale       DONE from a connection that never sent READY must not crash
  slow-sender a frame sent a byte at a time does not hold up other clients
  pipelined   many frames in one write are all read
  send-close  many frames, then the producer stops sending: all are still read,
              though the first read sees only the head of them
  double-ready READY twice on one connection is still one worker
  worker-lost a worker that disconnects mid-task gives the task back;
              after four lost workers the producer gets FAILED "worker lost"
  done-check  a worker can answer only the task it holds
  non-reader  a producer that never reads its replies is disconnected
"""
import random
import socket
import struct
import sys
import threading
import time

sys.path.insert(0, __import__("os").path.dirname(__file__))
from qwire import *  # noqa

DAEMON = sys.argv[1]
PORT = int(sys.argv[2]) if len(sys.argv) > 2 else 16391
results = []


def report(name, ok, detail=""):
    results.append(ok)
    print(f"RESULT {name} {'PASS' if ok else 'FAIL'} {detail}".rstrip(), flush=True)


def fresh():
    return Daemon(DAEMON, PORT)


def t_roundtrip():
    d = fresh()
    try:
        w = Conn(PORT)
        w.send(READY)
        time.sleep(0.05)
        p = Conn(PORT)
        rnd = random.Random(1)
        sizes = [0, 1, 15, 16, 17, 100, 500, 960, 1019]
        sent = []
        for i, n in enumerate(sizes):
            typ = b"test"
            payload = bytes(rnd.getrandbits(8) for _ in range(n))
            p.send(SUBMIT, submit_body(typ, payload))
            t, body = p.recv()
            if t != OK:
                report("roundtrip/submit", False, f"size {n}: reply type {t}")
                return
            sent.append((body[:4], typ, payload))
        exact = types_ok = 0
        for tid, typ, payload in sent:
            t, body = w.recv()
            if t != TASK:
                break
            tl = body[4]
            if body[:4] == tid and body[5 + tl:] == payload:
                exact += 1
            if body[5:5 + tl] == typ:
                types_ok += 1
            w.send(DONE, body[:4])
        report("roundtrip/payloads-byte-exact", exact == len(sizes), f"{exact}/{len(sizes)} sizes 0-1019 B")
        report("roundtrip/types-intact", types_ok == len(sizes), f"{types_ok}/{len(sizes)}")
        dones = 0
        try:
            while dones < len(sizes):
                t, body = p.recv(timeout=2)
                if t == DONE:
                    dones += 1
        except Exception:
            pass
        report("roundtrip/done-forwarded-to-producer", dones == len(sizes), f"{dones}/{len(sizes)}")
    finally:
        d.stop()


def t_oversize():
    d = fresh()
    try:
        p = Conn(PORT)
        p.send(SUBMIT, submit_body(b"t", b"x" * 1023))  # body 1,025 B
        t, body = p.recv()
        report("oversize/error-0x03", t == ERROR and body[:1] == bytes([ERR_PAYLOAD_TOO_BIG]),
               f"type {t} code {body[:1].hex()}")
        closed = False
        try:
            p.recv(timeout=1)
        except ConnectionError:
            closed = True
        except Exception:
            closed = False
        report("oversize/connection-closed", closed)
        report("oversize/daemon-alive", d.alive())
    finally:
        d.stop()


def fill_until_refused(p, size):
    payload = b"x" * size
    n = 0
    while n < 500000:
        p.send(SUBMIT, submit_body(b"fill", payload))
        t, body = p.recv()
        if t == OK:
            n += 1
            continue
        return n, t, body
    return n, None, b""


def t_refusal_liveness(size):
    d = fresh()
    try:
        p = Conn(PORT)
        accepted, t, body = fill_until_refused(p, size)
        report(f"refusal-{size}/error-0x01", t == ERROR and body[:1] == bytes([ERR_QUEUE_FULL]),
               f"accepted {accepted}, then type {t} '{body[1:].decode(errors='replace')}'")
        # the same size again: the reply must be a proper frame, so the stream is in sync
        p.send(SUBMIT, submit_body(b"fill", b"x" * size))
        t2, body2 = p.recv()
        p.send(HEARTBEAT)
        t3, _ = p.recv()
        report(f"refusal-{size}/connection-in-sync", t2 in (OK, ERROR) and t3 == PONG,
               f"next submit -> type {t2}, heartbeat -> type {t3}")
        expected = accepted + (1 if t2 == OK else 0)

        # a worker that arrives only now must still get in and drain everything
        drained = 0
        why = ""
        try:
            w = Conn(PORT)
            w.send(READY)
            deadline = time.time() + 60
            while drained < expected and time.time() < deadline:
                tt, bb = w.recv(timeout=3)
                if tt == TASK:
                    drained += 1
                    w.send(DONE, bb[:4])
                elif tt == ERROR:
                    why = f"READY refused: '{bb[1:].decode(errors='replace')}'"
                    break
        except ConnectionError:
            why = "the daemon closed the worker's connection (no memory for it)"
        except Exception as e:  # timeout
            why = f"no task arrived ({type(e).__name__})"
        report(f"liveness-{size}/late-worker-drains-all", drained == expected,
               f"drained {drained}/{expected}" + (f"; {why}" if why else ""))
        # producer side should still work afterwards
        try:
            p.send(SUBMIT, submit_body(b"fill", b"y" * size))
            while True:
                t4, _ = p.recv(timeout=3)
                if t4 in (OK, ERROR):
                    break
            report(f"liveness-{size}/queue-usable-after", t4 == OK, f"type {t4}")
        except Exception as e:
            report(f"liveness-{size}/queue-usable-after", False, type(e).__name__)
        report(f"liveness-{size}/daemon-alive", d.alive())
    finally:
        d.stop()


def t_stale():
    d = fresh()
    try:
        w = Conn(PORT)
        w.send(READY)
        time.sleep(0.05)
        p = Conn(PORT)
        p.send(SUBMIT, submit_body(b"t", b"A" * 16))   # dispatched to w and freed
        time.sleep(0.1)
        c = Conn(PORT)                                  # may reuse the freed block
        time.sleep(0.05)
        c.send(DONE, struct.pack(">I", 1))              # DONE without READY
        time.sleep(0.3)
        report("stale/done-without-ready-no-crash", d.alive(),
               "" if d.alive() else f"exit {d.p.returncode}")
    finally:
        d.stop()


def stats():
    """idle workers, busy workers, waiting tasks"""
    c = Conn(PORT)
    try:
        c.send(STATS)
        t, body = c.recv()
        return struct.unpack(">LLL", body[:12])
    finally:
        c.close()


def recv_or_none(c, timeout):
    try:
        return c.recv(timeout)
    except (socket.timeout, TimeoutError):
        return None


def t_slow_sender():
    """a frame that arrives a byte at a time must not hold up anyone else"""
    d = fresh()
    try:
        w = Conn(PORT)
        w.send(READY)
        b = Conn(PORT)
        a = Conn(PORT)
        time.sleep(0.05)
        data = frame(SUBMIT, submit_body(b"slow", b"0123456789"))
        worst = [0.0]
        done = threading.Event()

        def heartbeats():
            while not done.is_set():
                t0 = time.time()
                b.send(HEARTBEAT)
                b.recv(10)
                worst[0] = max(worst[0], time.time() - t0)
                time.sleep(0.02)
        th = threading.Thread(target=heartbeats)
        th.start()
        for byte in data:                       # 21 bytes, about 3 s
            a.send_raw(bytes([byte]))
            time.sleep(0.15)
        done.set()
        th.join()
        report("slow-sender/others-not-delayed", worst[0] < 0.1,
               f"worst heartbeat {worst[0] * 1000:.1f} ms while one frame took {len(data) * 0.15:.1f} s")
        t, _ = a.recv()
        task = recv_or_none(w, 3)
        report("slow-sender/frame-accepted-whole",
               t == OK and task is not None and task[0] == TASK and task[1].endswith(b"slow0123456789"),
               f"reply type {t}")

        # half a frame, then the peer goes away: the daemon drops it and goes on
        c = Conn(PORT)
        c.send_raw(data[:9])
        time.sleep(0.1)
        c.close()
        time.sleep(0.2)
        p = Conn(PORT)
        p.send(SUBMIT, submit_body(b"t", b"after"))
        t2, _ = p.recv()
        report("slow-sender/half-frame-then-close", d.alive() and t2 == OK, f"next submit -> type {t2}")
    finally:
        d.stop()


def t_pipelined():
    """many frames in one write are all read"""
    d = fresh()
    try:
        p = Conn(PORT)
        n = 1000
        p.send_raw(b"".join(frame(SUBMIT, submit_body(b"p", struct.pack(">I", i))) for i in range(n)))
        ids = []
        for _ in range(n):
            t, body = p.recv()
            if t != OK:
                break
            ids.append(struct.unpack(">I", body[:4])[0])
        report("pipelined/one-write-many-frames", len(ids) == n and ids == sorted(ids),
               f"{len(ids)}/{n} OK in order")
    finally:
        d.stop()


def t_send_then_close():
    """frames sent just before the producer half-closes are all read"""
    d = fresh()
    try:
        for n in (300, 3000):
            p = Conn(PORT)
            p.send_raw(b"".join(frame(SUBMIT, submit_body(b"c", bytes(100))) for _ in range(n)))
            p.s.shutdown(socket.SHUT_WR)          # the daemon sees EOF behind the frames
            oks = 0
            try:
                while True:
                    t, _ = p.recv()
                    oks += t == OK
            except (ConnectionError, socket.timeout):
                pass
            p.close()
            report(f"send-close/all-read-{n}", oks == n, f"{oks}/{n} OK")
    finally:
        d.stop()


def t_double_ready():
    """READY twice on one connection is still one worker"""
    d = fresh()
    try:
        w = Conn(PORT)
        w.send(READY)
        w.send(READY)
        time.sleep(0.1)
        idle, busy, _ = stats()
        report("double-ready/one-worker", (idle, busy) == (1, 0), f"idle/busy {idle}/{busy}")
        w.close()
        time.sleep(0.2)
        idle, busy, _ = stats()
        report("double-ready/none-left-after-close", (idle, busy) == (0, 0), f"idle/busy {idle}/{busy}")
    finally:
        d.stop()


def t_worker_lost():
    """a worker that disconnects mid-task gives the task back"""
    d = fresh()
    try:
        p = Conn(PORT)
        p.send(SUBMIT, submit_body(b"job", b"payload-1"))
        t, body = p.recv()
        task_id = body[:4]

        w1 = Conn(PORT)
        w1.send(READY)
        t1 = w1.recv()
        w1.close()                               # dies before DONE

        w2 = Conn(PORT)
        w2.send(READY)
        t2 = recv_or_none(w2, 3)
        same = t2 is not None and t2[0] == TASK and t2[1][:4] == task_id and t2[1].endswith(b"payload-1")
        report("worker-lost/task-goes-to-next-worker", t1[0] == TASK and same,
               "same task id and payload" if same else f"second worker got {t2}")
        w2.send(DONE, task_id)
        r = recv_or_none(p, 3)
        report("worker-lost/producer-gets-done", r is not None and r == (DONE, task_id), f"{r}")
        w2.close()
        time.sleep(0.1)

        # a task that loses every worker it is given is failed, not kept for ever
        p.send(SUBMIT, submit_body(b"poison", b""))
        t, body = p.recv()
        poison = body[:4]
        taken = 0
        for _ in range(4):
            w = Conn(PORT)
            w.send(READY)
            got = recv_or_none(w, 3)
            if got and got[0] == TASK and got[1][:4] == poison:
                taken += 1
            w.close()
            time.sleep(0.1)
        r = recv_or_none(p, 3)
        ok = r is not None and r[0] == FAILED and r[1][:4] == poison and r[1][4:] == b"worker lost"
        report("worker-lost/failed-after-four-workers", taken == 4 and ok and stats()[2] == 0,
               f"given to {taken} workers, producer got {r}")
    finally:
        d.stop()


def t_done_check():
    """a worker can answer only the task it holds"""
    d = fresh()
    try:
        w = Conn(PORT)
        w.send(READY)
        time.sleep(0.05)
        p = Conn(PORT)
        p.send(SUBMIT, submit_body(b"t", b"x"))
        p.recv()
        t, body = w.recv()
        task_id = struct.unpack(">I", body[:4])[0]
        w.send(DONE, struct.pack(">I", task_id + 1000))
        e = w.recv()
        report("done-check/wrong-id-refused", e[0] == ERROR and e[1][:1] == bytes([ERR_INVALID_MSG]), f"{e}")
        w.send(DONE, struct.pack(">I", task_id))
        r = recv_or_none(p, 3)
        report("done-check/right-id-accepted", r == (DONE, struct.pack(">I", task_id)), f"{r}")
    finally:
        d.stop()


def t_non_reader():
    """a producer that never reads its replies is disconnected, not waited for"""
    d = fresh()
    try:
        b = Conn(PORT)
        x = Conn.__new__(Conn)
        x.buf = b""
        x.s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        # a small receive buffer, set before connecting: only then is the TCP
        # window small (set after, macOS keeps queuing the unread replies)
        x.s.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4096)
        x.s.settimeout(5.0)
        x.s.connect(("127.0.0.1", PORT))
        burst = frame(SUBMIT, submit_body(b"t", b"z" * 8)) * 500
        worst = 0.0
        closed = False
        t0 = time.time()
        while time.time() - t0 < 15 and not closed:
            try:
                x.s.sendall(burst)
            except OSError:
                closed = True
            h0 = time.time()
            b.send(HEARTBEAT)
            b.recv(10)
            worst = max(worst, time.time() - h0)
        report("non-reader/disconnected", closed, f"after {time.time() - t0:.1f} s")
        report("non-reader/others-not-delayed", worst < 0.2 and d.alive(), f"worst heartbeat {worst * 1000:.1f} ms")
    finally:
        d.stop()


if __name__ == "__main__":
    print(f"daemon {DAEMON} port {PORT}", flush=True)
    t_roundtrip()
    t_oversize()
    for size in (16, 32, 100, 900):
        t_refusal_liveness(size)
    t_stale()
    t_slow_sender()
    t_pipelined()
    t_send_then_close()
    t_double_ready()
    t_worker_lost()
    t_done_check()
    t_non_reader()
    print(f"SUMMARY passed={sum(results)} failed={len(results) - sum(results)}", flush=True)
