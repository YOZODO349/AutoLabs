"""Live screen feed: the tablet encodes its screen as video, we keep the newest frame.

Uses the scrcpy server (the open-source screen-mirroring tool) on the tablet and
the PyAV library on this PC to decode. Read-only: it never touches any app's data.
"""
from __future__ import annotations

import re
import socket
import subprocess
import threading
import time
from collections import deque
from itertools import count
from pathlib import Path

import numpy as np

import av

from ..android_env import system_env
from .adb import DIRECT, DeviceError, direct_cmd

SERVER_VERSION = "5.0.1"
# 自己编的版本：虚拟屏加了 STEAL_TOP_FOCUS_DISABLED，点虚拟屏不再抢走手机/平板屏幕的焦点（不打断打字、语音输入）。
# 怎么编：tools/scrcpy/build_server.sh；协议和官方 5.0.1 一样。
SERVER_LOCAL = Path(__file__).resolve().parents[3] / "vendor" / f"scrcpy-server-{SERVER_VERSION}-gp"
SERVER_REMOTE = "/data/local/tmp/scrcpy-server.jar"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
# Two reconnects can share the same clock tick. Give each stream a distinct preview tag.
_GENERATIONS = count(time.monotonic_ns())


class StreamStartError(DeviceError):
    """Keep the segment label short. Only the run log needs the service output."""

    def __init__(self, stage: str, code: int | None, diagnostic: str):
        reason = "超时" if code is None else f"失败（画面服务退出码 {code}）"
        # Exit code 137 alone says nothing about why the service was stopped.
        # Show a cause only if the display service actually reported it.
        message = stage + reason
        if re.search(r"\bSecurityException:\s*Requires\s+(?:android\.permission\.)?ADD_TRUSTED_DISPLAY\b", diagnostic):
            message += "。系统拒绝创建受信任的后台屏幕（ADD_TRUSTED_DISPLAY）"
        elif "Could not create display" in diagnostic:
            message += "。系统未能创建后台屏幕，请导出本轮报告"
        elif stage == "获取后台屏幕编号":
            message += "。未收到屏幕编号，请导出本轮报告"
        super().__init__(message)
        self.diagnostic = diagnostic


class ScreenStream:
    def __init__(self, serial: str, width: int, height: int, port: int = 27183,
                 bit_rate: int = 8_000_000, max_fps: int = 15, new_display: str | None = None,
                 encoder: str | None = None):
        """new_display="1280x800/200": do not mirror the tablet's own screen; make a separate
        off-screen display of that size and density (a "virtual display") and stream that."""
        self.serial, self.w, self.h, self.port = serial, width, height, port
        self.new_display, self.display_id = new_display, None
        self.bit_rate, self.max_fps, self.encoder = bit_rate, max_fps, encoder
        self._frame: np.ndarray | None = None
        self._pending: av.VideoFrame | None = None
        self._frame_time = 0.0
        self.frames = 0
        self._generation = next(_GENERATIONS)
        self.disconnected = False
        self._lock = threading.Lock()
        self._procs: list[subprocess.Popen] = []

    def _adb(self, *args: str) -> list[str]:
        if self.serial == DIRECT:       # running on the phone itself: no adb, the server's socket is local
            return direct_cmd(args) or ["true"]
        return ["adb", "-s", self.serial, *args]

    def _connect(self, timeout: float) -> socket.socket:
        if self.serial == DIRECT:
            sk = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            sk.settimeout(timeout)
            try:
                sk.connect("\0scrcpy")     # the server's "localabstract:scrcpy" socket
            except OSError:
                sk.close()
                raise
            return sk
        return socket.create_connection(("127.0.0.1", self.port), timeout=timeout)

    def start(self, timeout: float = 20) -> None:
        env = system_env() if self.serial == DIRECT else None
        # a server left over from a crashed session would block the new one
        subprocess.run(self._adb("shell", "pkill -f com.genymobile.scrcpy.Server"), capture_output=True,
                       creationflags=NO_WINDOW, env=env)
        subprocess.run(self._adb("push", str(SERVER_LOCAL), SERVER_REMOTE), check=True,
                       capture_output=True, creationflags=NO_WINDOW, env=env)
        subprocess.run(self._adb("forward", f"tcp:{self.port}", "localabstract:scrcpy"), check=True,
                       capture_output=True, creationflags=NO_WINDOW, env=env)
        # In direct mode the local sh must become the server. Otherwise stop()
        # can kill only the wrapper, leaving an idle virtual display alive.
        server = subprocess.Popen(self._adb(
            "shell", f"CLASSPATH={SERVER_REMOTE}", *(["exec"] if self.serial == DIRECT else []),
            "app_process", "/", "com.genymobile.scrcpy.Server",
            SERVER_VERSION, "tunnel_forward=true", "audio=false", "control=false", "cleanup=false",
            "send_device_meta=false", "send_dummy_byte=false",
            *([f"new_display={self.new_display}", "vd_system_decorations=false"] if self.new_display
              else [f"max_size={max(self.w, self.h)}"]),
            f"video_bit_rate={self.bit_rate}", *([f"video_encoder={self.encoder}"] if self.encoder else []),
            f"max_fps={self.max_fps}"), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            creationflags=NO_WINDOW, env=env)
        self._procs.append(server)
        # One reader owns stdout (including stderr). Reading it again on exit lost
        # scrcpy's actual error whenever the display-id reader got there first.
        lines = deque(maxlen=10)
        denials = deque(maxlen=1)
        reader = threading.Thread(target=self._read_server_log, args=(server, lines, denials), daemon=True)
        reader.start()
        deadline = time.monotonic() + timeout

        def fail(stage):
            code = server.poll()   # before stop() kills a timed-out service
            self.stop()
            reader.join(timeout=0.5)
            details = " | ".join(lines.copy()) or "无服务输出"
            # The last ten messages may all be cleanup messages. Keep the last
            # trusted-display denial even if the log ring has already turned over.
            denial = denials[0] if denials else ""
            if denial and denial not in details:
                details = denial + " | " + details
            profile = self.new_display or "主屏"
            raise StreamStartError(stage, code, f"scrcpy {SERVER_VERSION}-gp {profile} {self.encoder or '默认编码器'} · {details}")

        while server.poll() is None and time.monotonic() < deadline:
            sock = None
            try:
                sock = self._connect(min(2, max(0.001, deadline - time.monotonic())))
                # A connected service can hang before sending even its codec id.
                sock.settimeout(max(0.001, deadline - time.monotonic()))
                if sock.recv(1, socket.MSG_PEEK):
                    sock.settimeout(None)
                    self._sock = sock
                    break
            except OSError:
                pass
            if sock is not None:
                sock.close()
            time.sleep(min(0.3, max(0, deadline - time.monotonic())))
        else:
            fail("启动后台画面流" if self.new_display else "启动画面流")
        threading.Thread(target=self._read, daemon=True).start()
        while self.new_display and self.display_id is None:
            if time.monotonic() > deadline or server.poll() is not None:
                fail("获取后台屏幕编号")
            time.sleep(0.05)
        # an empty virtual display draws nothing, so there is no picture until an app is started on it
        while not self.frames and not self.new_display:
            if time.monotonic() > deadline or server.poll() is not None:
                fail("等待首帧画面")
            time.sleep(0.05)

    def _read_server_log(self, server: subprocess.Popen, lines: deque, denials: deque) -> None:
        """The server prints "New display: 1280x800/200 (id=12)"; taps and app starts need that id."""
        with server.stdout as output:
            for line in output:
                m = re.search(rb"New display.*id=(\d+)", line)
                if self.new_display and m and int(m.group(1)) > 0:
                    self.display_id = int(m.group(1))
                text = line[:320].decode(errors="replace").strip()
                if "SecurityException" in text and "ADD_TRUSTED_DISPLAY" in text:
                    denials.append(text)
                # A long Java stack must not evict the exception or its cause.
                if text and not text.startswith("at "):
                    lines.append(text)

    def _recv(self, n: int) -> bytes:
        buf = bytearray()
        while len(buf) < n:
            chunk = self._sock.recv(n - len(buf))
            if not chunk:
                raise ConnectionError("stream closed")
            buf += chunk
        return bytes(buf)

    def _read(self) -> None:
        """scrcpy 5 wire format: 4 bytes codec name, then 12-byte headers.

        Top bit of a header set = "session" header carrying width and height, no data.
        Otherwise: 8 bytes flags+timestamp, 4 bytes length, then that much video data.
        """
        codec = av.CodecContext.create("h264", "r")
        codec.thread_type = "NONE"      # decode on the spot, no look-ahead delay
        codec.flags |= av.codec.context.Flags.low_delay
        config = b""
        try:
            if self._recv(4) != b"h264":
                raise ConnectionError("unexpected video codec")
            while True:
                head = self._recv(12)
                if head[0] & 0x80:      # session header: picture size (again after a rotation)
                    self.w, self.h = int.from_bytes(head[4:8], "big"), int.from_bytes(head[8:], "big")
                    continue
                data = self._recv(int.from_bytes(head[8:], "big"))
                if head[0] & 0x40:      # configuration packet: must travel with the next picture
                    config = data
                    continue
                # av.Packet(bytes) 直接借用 Python 的 bytes，后面没有解码器要求的补白；解码器找起始码时会多读几个字节，
                # 数据正好贴着内存页末尾时就读到页外，整个进程崩溃（2026-12-02 手机上两次 SIGSEGV，安卓的内存分配器
                # 会把大块内存贴着页尾放）。先按大小新建包（带补白）再把数据拷进去。
                raw = config + data
                packet = av.Packet(len(raw))
                packet.update(raw)
                for frame in codec.decode(packet):
                    self._put(frame)
                config = b""
        except (OSError, ConnectionError):
            return
        finally:
            self.disconnected = True

    def _put(self, frame: av.VideoFrame) -> None:
        # H.264 must be decoded in order. Only convert frames actually used by OCR/preview.
        with self._lock:
            self._pending, self._frame = frame, None
            self._frame_time = time.monotonic()
            self.frames += 1

    def latest(self) -> tuple[np.ndarray, float]:
        """Newest frame and how many seconds ago it arrived.

        A still screen sends no new frames, so an old frame can still be current.
        """
        with self._lock:
            return self._image_locked(), time.monotonic() - self._frame_time

    def _image_locked(self) -> np.ndarray | None:
        if self.disconnected:
            return None
        if self._pending is not None:
            self._frame = self._pending.to_ndarray(format="bgr24")
            self._pending = None
        return self._frame

    def preview(self, width: int, seen: str) -> tuple[str, np.ndarray | None]:
        """The caller already displays this exact stream, frame and preview size."""
        with self._lock:
            if self.disconnected or not self.frames:
                return "", None
            tag = f"{self._generation}-{self.frames}-{width}"
            return tag, None if tag == seen else self._image_locked()

    def alive(self) -> bool:
        return not self.disconnected and bool(self._procs) and all(p.poll() is None for p in self._procs)

    def stop(self) -> None:
        self.disconnected = True
        if getattr(self, "_sock", None):
            self._sock.close()
        for p in self._procs:
            p.kill()
            try:
                p.wait(timeout=1)
            except subprocess.TimeoutExpired:
                pass
        self._procs.clear()
        subprocess.run(self._adb("forward", "--remove", f"tcp:{self.port}"), capture_output=True,
                       creationflags=NO_WINDOW, env=system_env() if self.serial == DIRECT else None)
