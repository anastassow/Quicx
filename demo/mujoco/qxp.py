"""Just enough QXP for the demo: start a daemon, submit without blocking, read the stats."""
import os
import platform
import signal
import socket
import struct
import subprocess
import tempfile
import time

SUBMIT, OK, ERROR, READY, DONE, FAILED, TASK = 0x01, 0x02, 0x03, 0x04, 0x05, 0x06, 0x07
STATS, STATS_RESPONSE, SUBMIT_VALUED = 0x0B, 0x0C, 0x0D

# a task's payload is one fixed 48-byte record, so every task has the same block
# size (112 B) and any waiting task can make room for any new one
RECORD = struct.Struct(">IHBBd")      # frame id, ring slot, camera, kind, submit time
PAYLOAD_LEN = 48
KIND_FRAME, KIND_STOP, KIND_GO = 0, 1, 2


def frame(t, body=b""):
    return struct.pack(">BBI", 1, t, len(body)) + body


def record(frame_id, slot, cam, kind, t):
    return RECORD.pack(frame_id, slot, cam, kind, t).ljust(PAYLOAD_LEN, b"\0")


def parse_record(b):
    return RECORD.unpack(b[:RECORD.size])


class _RUsageInfoV2:
    """macOS <sys/resource.h> struct rusage_info_v2, for proc_pid_rusage"""
    fields = ["ri_user_time", "ri_system_time", "ri_pkg_idle_wkups", "ri_interrupt_wkups", "ri_pageins",
              "ri_wired_size", "ri_resident_size", "ri_phys_footprint", "ri_proc_start_abstime",
              "ri_proc_exit_abstime", "ri_child_user_time", "ri_child_system_time", "ri_child_pkg_idle_wkups",
              "ri_child_interrupt_wkups", "ri_child_pageins", "ri_child_elapsed_abstime", "ri_diskio_bytesread",
              "ri_diskio_byteswritten"]


_libproc = None


def memory_kb(pid):
    """a process's physical memory, in KB: on macOS its physical footprint (what
    Activity Monitor shows; RSS there keeps counting pages a process has handed
    back with MADV_FREE_REUSABLE), on Linux VmRSS. -1 when it cannot be read."""
    global _libproc
    if pid is None:
        return -1
    if platform.system() == "Darwin":
        import ctypes
        if _libproc is None:
            _libproc = ctypes.CDLL("/usr/lib/libproc.dylib")
            _RUsageInfoV2.ctype = type("rusage_info_v2", (ctypes.Structure,), {
                "_fields_": [("ri_uuid", ctypes.c_uint8 * 16)] + [(f, ctypes.c_uint64) for f in _RUsageInfoV2.fields]})
        info = _RUsageInfoV2.ctype()
        if _libproc.proc_pid_rusage(int(pid), 2, ctypes.byref(info)) != 0:     # RUSAGE_INFO_V2
            return -1
        return info.ri_phys_footprint // 1024
    try:
        with open(f"/proc/{pid}/status") as f:
            for line in f:
                if line.startswith("VmRSS:"):
                    return int(line.split()[1])
    except OSError:
        pass
    return -1


MEMORY_MEASURE = "physical footprint" if platform.system() == "Darwin" else "RSS"


def port_open(port):
    try:
        socket.create_connection(("127.0.0.1", port), timeout=0.2).close()
        return True
    except OSError:
        return False


class Daemon:
    """`quicx start --port P --config F` in the foreground; stopped with SIGTERM."""

    def __init__(self, binary, port, pool_size, admission, log_dir, extra=""):
        if port_open(port):
            raise RuntimeError(f"port {port} is already in use (an old demo still running? `quicx stop --port {port}`)")
        self.port = port
        self.conf = os.path.join(log_dir, f"quicx-{port}.conf")
        with open(self.conf, "w") as f:
            f.write(f"[server]\nport = {port}\n\n[memory]\npool_size = {pool_size}\n\n"
                    f"[allocator]\nadmission = {admission}\n{extra}")
        self.log = open(os.path.join(log_dir, f"quicx-{port}.log"), "ab")
        self.p = subprocess.Popen([binary, "start", "--port", str(port), "--config", self.conf],
                                  stdout=self.log, stderr=self.log)
        for _ in range(100):
            if self.p.poll() is not None:
                raise RuntimeError(f"quicx exited with {self.p.returncode}; see {self.log.name}")
            if port_open(port):
                return
            time.sleep(0.05)
        raise RuntimeError("quicx never accepted connections")

    def mem_kb(self):
        return memory_kb(self.p.pid)

    def stop(self):
        if self.p.poll() is None:
            self.p.send_signal(signal.SIGTERM)
            try:
                self.p.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.p.kill()
                self.p.wait()
        # the daemon leaves its pid file and CLI socket behind when it is
        # signalled; this one is gone, so they are stale: remove them
        for ext in ("pid", "sock"):
            try:
                os.remove(f"/tmp/quicx-{self.port}.{ext}")
            except OSError:
                pass


class Producer:
    """One TCP connection that submits and never blocks on a reply.

    Every SUBMIT gets exactly one OK or ERROR, in order, so replies are matched
    to a FIFO of pending submits. DONE and FAILED carry the task id."""

    def __init__(self, port):
        self.s = socket.create_connection(("127.0.0.1", port))
        self.s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self.s.setblocking(False)
        self.buf = b""
        self.out = b""

    def submit(self, typ, payload, level=None):
        if level is None:
            self.out += frame(SUBMIT, bytes([len(typ)]) + typ + payload)
        else:
            self.out += frame(SUBMIT_VALUED, bytes([level, len(typ)]) + typ + payload)
        self.flush()

    def flush(self):
        while self.out:
            try:
                n = self.s.send(self.out)
            except (BlockingIOError, InterruptedError):
                return
            self.out = self.out[n:]

    def poll(self):
        """every complete frame received so far, as (type, body)"""
        self.flush()
        while True:
            try:
                chunk = self.s.recv(65536)
            except (BlockingIOError, InterruptedError):
                break
            if not chunk:
                raise ConnectionError("quicx closed the producer connection")
            self.buf += chunk
        msgs = []
        while len(self.buf) >= 6:
            _, t, n = struct.unpack(">BBI", self.buf[:6])
            if len(self.buf) < 6 + n:
                break
            msgs.append((t, self.buf[6:6 + n]))
            self.buf = self.buf[6 + n:]
        return msgs


HDR = struct.Struct(">IIIIQQQQQQQQB")
CLS = struct.Struct(">III")


def stats(port):
    """the live counters, read over the CLI's unix socket (what `quicx status` shows)"""
    path = "/tmp/quicx.sock" if port == 16381 else f"/tmp/quicx-{port}.sock"
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(0.5)
    try:
        s.connect(path)
        s.sendall(frame(STATS))
        buf = b""
        while True:
            if len(buf) >= 6:
                n = struct.unpack(">I", buf[2:6])[0]
                if len(buf) >= 6 + n:
                    break
            c = s.recv(65536)
            if not c:
                return None
            buf += c
    except OSError:
        return None
    finally:
        s.close()
    body = buf[6:]
    h = HDR.unpack(body[:HDR.size])
    out = dict(idle=h[0], busy=h[1], queued=h[2], submitted=h[4], completed=h[5], failed=h[6],
               pool=h[8], usable=h[9], used=h[10], evicted=h[11], classes=[])
    off = HDR.size
    for _ in range(h[12]):
        bs, tot, alloc = CLS.unpack(body[off:off + CLS.size])
        out["classes"].append((bs, tot, alloc))
        off += CLS.size
    return out


def frames_dir():
    base = "/dev/shm" if os.path.isdir("/dev/shm") else tempfile.gettempdir()
    return tempfile.mkdtemp(prefix="quicx-demo-", dir=base)
