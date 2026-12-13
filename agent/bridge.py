"""Client for the agent bridge built into fallout1-ce (see src/game/agent_bridge.h).

The game listens on 127.0.0.1:<FALLOUT_AGENT_PORT> and speaks one JSON object
per line. While it waits for a command the game is frozen.
"""

import json
import os
import socket
import struct
import subprocess
import time
import zlib

DEFAULT_PORT = 47113


class BridgeError(Exception):
    pass


class Bridge:
    def __init__(self, port=DEFAULT_PORT, host="127.0.0.1"):
        self.host = host
        self.port = port
        self.sock = None
        self.buf = b""
        self.next_id = 1
        self.msg_seq = 0
        self.event_seq = 0
        self.inbox = {"messages": [], "events": [], "gvars": []}

    def connect(self, timeout=60.0):
        deadline = time.time() + timeout
        last = None
        while time.time() < deadline:
            try:
                self.sock = socket.create_connection((self.host, self.port), timeout=5)
                self.sock.settimeout(None)
                self.buf = b""
                return
            except OSError as exc:
                last = exc
                time.sleep(0.3)
        raise BridgeError("cannot connect to the game on port %d: %s" % (self.port, last))

    def close(self):
        if self.sock is not None:
            try:
                self.sock.close()
            finally:
                self.sock = None

    def call(self, cmd, timeout=180.0, **args):
        """Sends one command and waits for its answer."""
        if self.sock is None:
            raise BridgeError("not connected")

        request = {"id": self.next_id, "cmd": cmd}
        self.next_id += 1
        for key, value in args.items():
            if value is not None:
                request[key] = value

        self.sock.settimeout(timeout)
        try:
            self.sock.sendall((json.dumps(request) + "\n").encode("latin-1", "replace"))
            while True:
                while b"\n" not in self.buf:
                    chunk = self.sock.recv(1 << 16)
                    if not chunk:
                        raise BridgeError("the game closed the connection")
                    self.buf += chunk
                line, self.buf = self.buf.split(b"\n", 1)
                answer = json.loads(line.decode("utf-8", "replace"))
                if answer.get("id") == request["id"]:
                    return answer
        except socket.timeout:
            raise BridgeError("the game did not answer %r in %.0f s" % (cmd, timeout))

    def observe(self, **args):
        """Current state. New messages, events and flag changes are also kept
        in an inbox until `drain` is called."""
        answer = self.call("observe", since_msg=self.msg_seq, since_event=self.event_seq, **args)
        if answer.get("ok"):
            self.msg_seq = answer.get("msg_seq", self.msg_seq)
            self.event_seq = answer.get("event_seq", self.event_seq)
            self.inbox["messages"] += answer.get("messages") or []
            self.inbox["events"] += answer.get("events") or []
            self.inbox["gvars"] += answer.get("gvar_changes") or []
        return answer

    def drain(self, keep=()):
        """Takes what the game has told since the last time. Events of the
        kinds in `keep` stay for the next taker: the end of a game is not
        something to be thrown away with the chatter of a healing skill."""
        inbox = self.inbox
        self.inbox = {"messages": [], "events": [event for event in inbox["events"] if event.get("type") in keep], "gvars": []}
        if keep:
            inbox["events"] = [event for event in inbox["events"] if event.get("type") not in keep]
        return inbox

    def screenshot(self, png_path):
        """Saves the current frame as a PNG file."""
        raw_path = png_path + ".raw"
        answer = self.call("screenshot", path=raw_path)
        if not answer.get("ok"):
            raise BridgeError(answer.get("error", "screenshot failed"))
        try:
            with open(raw_path, "rb") as stream:
                data = stream.read()
        finally:
            if os.path.exists(raw_path):
                os.remove(raw_path)

        if data[:6] != b"FSHOT1":
            raise BridgeError("unexpected screenshot format")
        width, height = struct.unpack("<ii", data[6:14])
        # The game palette is 6 bits per channel.
        palette = bytes(min(255, value * 4) for value in data[14:14 + 768])
        pixels = data[14 + 768:]
        with open(png_path, "wb") as stream:
            stream.write(_png_indexed(width, height, palette, pixels))
        return png_path


def _png_indexed(width, height, palette, pixels):
    def chunk(tag, body):
        return struct.pack(">I", len(body)) + tag + body + struct.pack(">I", zlib.crc32(tag + body) & 0xFFFFFFFF)

    rows = bytearray()
    for y in range(height):
        rows.append(0)
        rows += pixels[y * width:(y + 1) * width]

    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 3, 0, 0, 0))
            + chunk(b"PLTE", palette)
            + chunk(b"IDAT", zlib.compress(bytes(rows), 6))
            + chunk(b"IEND", b""))


def game_binary(root):
    return os.path.join(root, "game", "Fallout Community Edition.app", "Contents", "MacOS", "Fallout Community Edition")


def launch_game(root, port=DEFAULT_PORT, log_path=None, folder=None):
    """Starts the game in agent mode. Returns the process. `folder` is the
    game folder to use instead of `root`/game: the game data and the
    application live there, and the game keeps its working files there."""
    env = dict(os.environ)
    env["FALLOUT_AGENT_PORT"] = str(port)
    log = open(log_path, "ab") if log_path else subprocess.DEVNULL
    folder = folder or os.path.join(root, "game")
    binary = os.path.join(folder, os.path.relpath(game_binary(root), os.path.join(root, "game")))
    return subprocess.Popen([binary], env=env, stdout=log, stderr=log, cwd=folder)
