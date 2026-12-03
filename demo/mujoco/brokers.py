"""The two things being compared, behind one small interface.

    submit(kind, record, level)   send one task; never waits on the worker
    events()                      [("accepted" | "refused" | "dropped", record), ...] since the last call
    stats()                       {"queued", "mem_kb"}; for quicx also everything `quicx status` reports

Both get the same records and the same learned levels. Only the queue differs."""
import struct
import subprocess
import warnings
from collections import deque

import qxp


def mem_kb(pid):
    """physical memory of a process: footprint on macOS, RSS on Linux (see qxp.memory_kb)"""
    return qxp.memory_kb(pid)


class QuicxBroker:
    def __init__(self, binary, port, pool, admission, log_dir):
        self.daemon = qxp.Daemon(binary, port, pool, admission, log_dir)
        self.port = port
        self.admission = admission
        self.prod = qxp.Producer(port)
        self.pending = deque()       # records waiting for their OK or ERROR, in order
        self.tasks = {}              # task id -> record
        self.out = []

    def submit(self, kind_name, rec, level):
        self.prod.submit(kind_name, rec, level)
        self.pending.append(rec)

    def events(self):
        for t, body in self.prod.poll():
            if t == qxp.OK:
                rec = self.pending.popleft()
                self.tasks[struct.unpack(">I", body[:4])[0]] = rec
                self.out.append(("accepted", rec))
            elif t == qxp.ERROR:
                self.out.append(("refused", self.pending.popleft()))
            elif t == qxp.DONE:
                self.tasks.pop(struct.unpack(">I", body[:4])[0], None)
            elif t == qxp.FAILED:            # evicted to make room for a more valuable task
                rec = self.tasks.pop(struct.unpack(">I", body[:4])[0], None)
                if rec:
                    self.out.append(("dropped", rec))
        out, self.out = self.out, []
        return out

    def stats(self):
        """the daemon's own counters, read over its CLI socket, plus the process's RSS"""
        st = qxp.stats(self.port) or {}
        st.setdefault("queued", 0)
        st["mem_kb"] = self.daemon.mem_kb()
        return st

    def worker_args(self):
        return ("quicx", self.port)

    def close(self):
        self.daemon.stop()


QUEUE = "quicx-demo"
DROPPED = "quicx-demo-dropped"


class RabbitBroker:
    """A classic RabbitMQ priority queue with the same length limit.

    Durable, because RabbitMQ 4 no longer allows transient shared queues; the
    messages themselves are transient (delivery_mode 1), like the frames.

    x-max-priority 15 gives the same 16 levels as quicx. Messages that overflow
    drop-head discards are dead-lettered to a second queue, so the demo knows
    exactly which ones were lost (and which were refused, with reject-publish)."""

    def __init__(self, url, max_length, overflow):
        warnings.filterwarnings("ignore", category=DeprecationWarning)
        import pika
        self.pika = pika
        self.url = url
        self.params = pika.URLParameters(url)
        self.params.heartbeat = 0
        try:
            self.conn = pika.BlockingConnection(self.params)
        except Exception as e:
            raise RuntimeError(f"cannot reach RabbitMQ at {url} ({e.__class__.__name__}). Start it "
                               "(brew services start rabbitmq) or run with --against refuse") from None
        self.version = self.conn._impl.server_properties.get("version", b"?")
        if isinstance(self.version, bytes):
            self.version = self.version.decode()
        self.overflow = overflow
        self.max_length = max_length
        self.ch = self.conn.channel()
        self.ch.queue_delete(QUEUE)
        self.ch.queue_delete(DROPPED)
        self.ch.queue_declare(DROPPED, durable=True)
        self.ch.queue_declare(QUEUE, durable=True, arguments={
            "x-max-priority": 15, "x-max-length": max_length, "x-overflow": overflow,
            "x-dead-letter-exchange": "", "x-dead-letter-routing-key": DROPPED})
        self.ch.confirm_delivery()           # so reject-publish shows up as a nack
        self.out = []
        self.pid = self._broker_pid()

    @staticmethod
    def _broker_pid():
        out = subprocess.run(["pgrep", "-f", "beam.smp"], capture_output=True, text=True).stdout.split()
        return int(out[0]) if out else None

    def submit(self, kind_name, rec, level):
        try:
            self.ch.basic_publish("", QUEUE, rec, self.pika.BasicProperties(priority=level, delivery_mode=1))
            self.out.append(("accepted", rec))       # confirmed: publisher confirms are on
        except self.pika.exceptions.NackError:
            self.out.append(("refused", rec))

    def events(self):
        for _ in range(500):
            m, _, body = self.ch.basic_get(DROPPED, auto_ack=True)
            if m is None:
                break
            self.out.append(("dropped", body))
        out, self.out = self.out, []
        return out

    def stats(self):
        q = self.ch.queue_declare(QUEUE, passive=True).method.message_count
        return {"queued": q, "mem_kb": mem_kb(self.pid)}

    def worker_args(self):
        return ("rabbitmq", self.url)

    def close(self):
        try:
            self.ch.queue_delete(QUEUE)
            self.ch.queue_delete(DROPPED)
            self.conn.close()
        except Exception:
            pass
