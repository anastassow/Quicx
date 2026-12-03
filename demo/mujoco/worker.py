"""A worker: takes one frame at a time, runs the act's detector on it, reports the score.

The detectors are real (thresholds on the rendered pixels); the run time is
padded to a fixed model time, so a worker keeps up with 1000/model_ms frames a
second, like a small CNN on an edge device. The same code serves quicx (QXP over
TCP) and RabbitMQ (AMQP, prefetch 1, ack after the work).

    leaf     the rover: share of yellow-brown, saturated leaf pixels
    rust     the inspection line: orange-brown corrosion on a part, not a brown label
    hotspot  the drone: a small, compact hot spot in a thermal frame, not a large glint

With a link (the drone act), the worker can only take and finish work while the
link is up: it is on the ground and the queue is in the air."""
import os
import socket
import sys
import struct
import time

import numpy as np

import qxp


SICK_SHARE = 0.03        # a frame is sick when this share of its pixels is yellow-brown leaf


def sick_mask(img):
    """the pixels the detector counts as diseased leaf (yellow-brown, saturated)"""
    f = img.astype(np.float32) / 255.0
    r, g, b = f[..., 0], f[..., 1], f[..., 2]
    mx, mn = f.max(-1), f.min(-1)
    sat = (mx - mn) / (mx + 1e-6)
    return (r > 0.45) & (r > g * 1.12) & (g > b * 1.6) & (sat > 0.55)


def sick_score(img):
    """1 when enough of the frame is yellow-brown leaf, else 0"""
    return 1 if sick_mask(img).mean() > SICK_SHARE else 0


def rust_mask(img):
    """orange-brown corrosion: saturated, red over green over blue. A label's
    brown is darker and greyer, so it stays out."""
    f = img.astype(np.float32) / 255.0
    r, g, b = f[..., 0], f[..., 1], f[..., 2]
    mx, mn = f.max(-1), f.min(-1)
    sat = (mx - mn) / (mx + 1e-6)
    return (r > 0.30) & (r > g * 1.45) & (g > b * 1.25) & (sat > 0.62)


RUST_PIXELS = 12


def rust_score(img):
    return 1 if int(rust_mask(img).sum()) >= RUST_PIXELS else 0


HOT = 168                # 8-bit thermal value counted as hot (the scale is in drone_scene.py)
HOT_MIN, HOT_MAX = 3, 90  # a hotspot is a few to a few dozen hot pixels; a glint is larger


def hot_mask(img):
    return img >= HOT


def hotspot_score(img):
    n = int(hot_mask(img).sum())
    return 1 if HOT_MIN <= n <= HOT_MAX else 0


DETECTORS = {"leaf": sick_score, "rust": rust_score, "hotspot": hotspot_score}


def analyse(payload, frames, model_ms, detect=sick_score):
    fid, _, cam, kind, t_sub = qxp.parse_record(payload)
    t0 = time.time()
    score = 0
    if kind == qxp.KIND_FRAME:
        try:
            score = detect(np.load(os.path.join(frames, f"{fid}.npy")))
        except Exception as e:     # a missing frame scores 0, and says so
            sys.stderr.write(f"worker: frame {fid} unreadable: {e!r}\n")
            score = 0
        rest = model_ms / 1000.0 - (time.time() - t0)
        if rest > 0:
            time.sleep(rest)
    return fid, kind, score, t_sub


def run_quicx(port, frames, tag, model_ms, results, detect, link):
    s = socket.create_connection(("127.0.0.1", port))
    s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    s.sendall(qxp.frame(qxp.READY))
    buf = b""
    while True:
        while len(buf) < 6 or len(buf) < 6 + struct.unpack(">I", buf[2:6])[0]:
            c = s.recv(65536)
            if not c:
                return
            buf += c
        _, t, n = struct.unpack(">BBI", buf[:6])
        body, buf = buf[6:6 + n], buf[6 + n:]
        if t != qxp.TASK:
            continue
        task_id = struct.unpack(">I", body[:4])[0]
        payload = body[5 + body[4]:]
        if link is not None:
            link.wait()
        results.put(("take", tag, qxp.parse_record(payload)[0], time.time()))
        fid, kind, score, t_sub = analyse(payload, frames, model_ms, detect)
        if link is not None:
            link.wait()
        # the score goes back to the app beside DONE (DONE carries only the id today)
        results.put(("done", tag, fid, kind, score, t_sub, time.time()))
        s.sendall(qxp.frame(qxp.DONE, struct.pack(">I", task_id)))


def run_rabbit(url, frames, tag, model_ms, results, detect, link):
    import warnings
    warnings.filterwarnings("ignore", category=DeprecationWarning)
    import pika
    from brokers import QUEUE
    params = pika.URLParameters(url)
    params.heartbeat = 0
    ch = pika.BlockingConnection(params).channel()
    ch.basic_qos(prefetch_count=1)

    def on_message(ch, method, props, body):
        if link is not None:
            link.wait()
        results.put(("take", tag, qxp.parse_record(body)[0], time.time()))
        fid, kind, score, t_sub = analyse(body, frames, model_ms, detect)
        if link is not None:
            link.wait()
        results.put(("done", tag, fid, kind, score, t_sub, time.time()))
        ch.basic_ack(method.delivery_tag)

    ch.basic_consume(QUEUE, on_message)
    ch.start_consuming()


def main(target, frames, tag, model_ms, results, detector="leaf", link=None):
    kind, where = target
    detect = DETECTORS[detector]
    try:
        if kind == "quicx":
            run_quicx(where, frames, tag, model_ms, results, detect, link)
            sys.stderr.write(f"worker {tag} ({kind}): the daemon closed the connection\n")
        else:
            run_rabbit(where, frames, tag, model_ms, results, detect, link)
    except KeyboardInterrupt:
        pass
    except Exception as e:      # say why the worker stopped: a silent stop reads as a slow queue
        sys.stderr.write(f"worker {tag} ({kind}) stopped: {e!r}\n")
