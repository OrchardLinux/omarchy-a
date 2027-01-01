#!/usr/bin/env python3
"""
omarchy-cast-bridge.py — Zero-idle-CPU Chromecast audio bridge for Omarchy A

Architecture:
  1. Passively watches LAN `_googlecast._tcp` mDNS events via `avahi-browse -r -p`
     (event-driven blocking read, zero polling loop).
  2. When NO audio-capable Chromecast devices exist on the LAN, creates ZERO PipeWire
     sinks (100% zero-clutter parity with AirPlay RAOP discovery).
  3. When a Chromecast audio-capable device appears, creates a PipeWire null sink:
       node.name          = omarchy.cast.<sanitized_id>
       node.nick          = <Friendly Device Name>
       node.description   = Chromecast · <Friendly Device Name>
       device.description = Chromecast · <Friendly Device Name>
       media.class        = Audio/Sink
     and removes the sink immediately when the device disappears or on daemon exit.
  4. Passively watches PipeWire default sink changes via `pactl subscribe`.
     ONLY when the user selects an `omarchy.cast.*` sink as default output does it
     start an ephemeral local HTTP audio stream + CastV2 session (pure-Python CastV2
     protobuf framing with optional `pychromecast` backend) and immediately tears down
     both stream and session when switching back to `iPad Speakers`.

Self-test (runs offline on macOS and Linux):
  python3 omarchy-cast-bridge.py --self-test
"""

from __future__ import annotations

import argparse
import http.server
import json
import logging
import os
import re
import select
import shutil
import signal
import socket
import socketserver
import ssl
import struct
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Sequence, Tuple

LOG = logging.getLogger("omarchy-cast-bridge")

SINK_PREFIX = "omarchy.cast."
CAST_DEFAULT_MEDIA_RECEIVER_APP_ID = "CC1AD845"

NS_CONNECTION = "urn:x-cast:com.google.cast.tp.connection"
NS_HEARTBEAT = "urn:x-cast:com.google.cast.tp.heartbeat"
NS_RECEIVER = "urn:x-cast:com.google.cast.receiver"
NS_MEDIA = "urn:x-cast:com.google.cast.media"

# Google Cast mDNS `ca` capability bits
CAP_VIDEO_OUT = 1 << 0
CAP_AUDIO_OUT = 1 << 2
CAP_MULTIZONE_GROUP = 1 << 5

_AVAHI_OCTAL_RE = re.compile(r"\\([0-9]{3})")
_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")


# ---------------------------------------------------------------------------
# Data models & mDNS parsing
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class CastDevice:
    service_key: str        # Unique key per mDNS service (service_name)
    device_id: str          # Stable Chromecast ID (TXT `id` or sanitized service)
    friendly_name: str      # Human name (TXT `fn` or service name)
    model: str              # Device model (TXT `md`)
    host: str               # Resolved IPv4/IPv6 address
    port: int               # CastV2 TLS port (usually 8009, group ports vary)
    capabilities: Optional[int]  # TXT `ca` bitmask if present
    interface: str = ""
    protocol: str = "IPv4"

    @property
    def sanitized_id(self) -> str:
        return sanitize_sink_id(self.device_id or self.friendly_name or self.service_key)

    @property
    def sink_name(self) -> str:
        return f"{SINK_PREFIX}{self.sanitized_id}"

    @property
    def description(self) -> str:
        return f"Chromecast · {self.friendly_name}"

    @property
    def is_audio_capable(self) -> bool:
        if self.capabilities is None:
            return True
        return bool(self.capabilities & (CAP_AUDIO_OUT | CAP_MULTIZONE_GROUP))


def unescape_avahi(text: str) -> str:
    """Decode Avahi parsable decimal escapes such as \\032 (space) -> UTF-8."""
    raw = bytearray()
    pos = 0
    for match in _AVAHI_OCTAL_RE.finditer(text):
        if match.start() > pos:
            raw.extend(text[pos:match.start()].encode("utf-8"))
        val = int(match.group(1), 10)
        if 0 <= val <= 255:
            raw.append(val)
        else:
            raw.extend(match.group(0).encode("utf-8"))
        pos = match.end()
    if pos < len(text):
        raw.extend(text[pos:].encode("utf-8"))
    return raw.decode("utf-8", errors="replace")


def sanitize_sink_id(raw: str) -> str:
    """Return a deterministic, PipeWire-safe lowercase identifier."""
    cleaned = _NON_ALNUM_RE.sub("_", raw.strip().lower()).strip("_")
    if not cleaned:
        cleaned = "device"
    return cleaned[:40]


def parse_avahi_txt(txt_field: str) -> Dict[str, str]:
    """Parse Avahi parsable TXT field (`\"k=v\" \"k2=v2\"`) into a dict."""
    result: Dict[str, str] = {}
    if not txt_field:
        return result
    # Match quoted tokens like "fn=Living Room" "id=abc123"
    tokens = re.findall(r'"((?:[^"\\]|\\.)*)"', txt_field)
    if not tokens:
        tokens = txt_field.split()
    for token in tokens:
        decoded = unescape_avahi(token)
        if "=" in decoded:
            key, val = decoded.split("=", 1)
            result[key.strip()] = val
    return result


def parse_avahi_line(line: str) -> Optional[Tuple[str, object]]:
    """
    Parse one output line from `avahi-browse -r -p _googlecast._tcp`.

    Returns:
      ("add", CastDevice) for resolved (`=`) records
      ("remove", (iface, proto, service_name)) for removal (`-`) records
      None for browse-only (`+`), cache-exhausted, or malformed lines.
    """
    line = line.rstrip("\r\n")
    if not line:
        return None
    parts = line.split(";")
    event = parts[0]

    if event == "-":
        if len(parts) < 4:
            return None
        iface = parts[1]
        proto = parts[2]
        service_name = unescape_avahi(parts[3])
        return ("remove", (iface, proto, service_name))

    if event != "=":
        return None

    # =;iface;proto;name;type;domain;hostname;address;port;txt...
    if len(parts) < 9:
        return None
    iface = parts[1]
    proto = parts[2]
    service_name = unescape_avahi(parts[3])
    address = parts[7].strip()
    try:
        port = int(parts[8].strip())
    except ValueError:
        return None
    txt_raw = ";".join(parts[9:]) if len(parts) > 9 else ""
    txt = parse_avahi_txt(txt_raw)

    if not address or port <= 0 or port > 65535:
        return None
    # Skip link-local IPv6 without zone or loopback self-addresses
    if address.startswith("127.") or address == "::1":
        return None

    friendly = txt.get("fn") or service_name
    dev_id = txt.get("id") or service_name
    model = txt.get("md") or "Chromecast"
    caps: Optional[int] = None
    if "ca" in txt:
        try:
            caps = int(txt["ca"], 0)
        except ValueError:
            caps = None

    device = CastDevice(
        service_key=service_name,
        device_id=dev_id,
        friendly_name=friendly.strip(),
        model=model.strip(),
        host=address,
        port=port,
        capabilities=caps,
        interface=iface,
        protocol=proto,
    )
    return ("add", device)


# ---------------------------------------------------------------------------
# Pure-Python CastV2 Protobuf Wire Codec (cast_channel.proto)
# ---------------------------------------------------------------------------

def _encode_varint(value: int) -> bytes:
    if value < 0:
        raise ValueError("varint must be non-negative")
    out = bytearray()
    while True:
        byte = value & 0x7F
        value >>= 7
        if value:
            out.append(byte | 0x80)
        else:
            out.append(byte)
            break
    return bytes(out)


def _decode_varint(data: bytes, offset: int) -> Tuple[int, int]:
    shift = 0
    result = 0
    n = len(data)
    while offset < n:
        byte = data[offset]
        offset += 1
        result |= (byte & 0x7F) << shift
        if not (byte & 0x80):
            return result, offset
        shift += 7
        if shift > 63:
            raise ValueError("varint overflow")
    raise ValueError("truncated varint")


def _encode_len_delimited(field_num: int, payload: bytes) -> bytes:
    tag = (field_num << 3) | 2
    return _encode_varint(tag) + _encode_varint(len(payload)) + payload


def _encode_varint_field(field_num: int, value: int) -> bytes:
    tag = (field_num << 3) | 0
    return _encode_varint(tag) + _encode_varint(value)


@dataclass
class CastMessage:
    """
    Minimal pure-Python representation of cast_channel.proto::CastMessage:
      1: required ProtocolVersion protocol_version = 0 (CASTV2_1_0)
      2: required string source_id
      3: required string destination_id
      4: required string namespace
      5: required PayloadType payload_type (0 = STRING, 1 = BINARY)
      6: optional string payload_utf8
      7: optional bytes payload_binary
    """
    source_id: str
    destination_id: str
    namespace: str
    payload_utf8: Optional[str] = None
    payload_binary: Optional[bytes] = None
    protocol_version: int = 0

    @property
    def payload_type(self) -> int:
        return 1 if self.payload_binary is not None and self.payload_utf8 is None else 0

    def payload_json(self) -> Optional[dict]:
        if not self.payload_utf8:
            return None
        try:
            obj = json.loads(self.payload_utf8)
            return obj if isinstance(obj, dict) else None
        except json.JSONDecodeError:
            return None

    def encode_protobuf(self) -> bytes:
        parts = [
            _encode_varint_field(1, self.protocol_version),
            _encode_len_delimited(2, self.source_id.encode("utf-8")),
            _encode_len_delimited(3, self.destination_id.encode("utf-8")),
            _encode_len_delimited(4, self.namespace.encode("utf-8")),
            _encode_varint_field(5, self.payload_type),
        ]
        if self.payload_type == 0:
            parts.append(_encode_len_delimited(6, (self.payload_utf8 or "").encode("utf-8")))
        else:
            parts.append(_encode_len_delimited(7, self.payload_binary or b""))
        return b"".join(parts)

    def encode_framed(self) -> bytes:
        body = self.encode_protobuf()
        return struct.pack(">I", len(body)) + body

    @classmethod
    def decode_protobuf(cls, data: bytes) -> "CastMessage":
        protocol_version = 0
        source_id = ""
        destination_id = ""
        namespace = ""
        payload_type = 0
        payload_utf8: Optional[str] = None
        payload_binary: Optional[bytes] = None

        offset = 0
        n = len(data)
        while offset < n:
            tag, offset = _decode_varint(data, offset)
            field_num = tag >> 3
            wire_type = tag & 0x07

            if wire_type == 0:
                val, offset = _decode_varint(data, offset)
                if field_num == 1:
                    protocol_version = val
                elif field_num == 5:
                    payload_type = val
            elif wire_type == 2:
                length, offset = _decode_varint(data, offset)
                if offset + length > n:
                    raise ValueError("truncated length-delimited field")
                chunk = data[offset:offset + length]
                offset += length
                if field_num == 2:
                    source_id = chunk.decode("utf-8", errors="replace")
                elif field_num == 3:
                    destination_id = chunk.decode("utf-8", errors="replace")
                elif field_num == 4:
                    namespace = chunk.decode("utf-8", errors="replace")
                elif field_num == 6:
                    payload_utf8 = chunk.decode("utf-8", errors="replace")
                elif field_num == 7:
                    payload_binary = chunk
            elif wire_type == 1:
                offset += 8
            elif wire_type == 5:
                offset += 4
            else:
                raise ValueError(f"unsupported protobuf wire type {wire_type}")

        if payload_type == 0 and payload_utf8 is None:
            payload_utf8 = ""
        return cls(
            source_id=source_id,
            destination_id=destination_id,
            namespace=namespace,
            payload_utf8=payload_utf8 if payload_type == 0 else None,
            payload_binary=payload_binary if payload_type == 1 else None,
            protocol_version=protocol_version,
        )


def _recv_exact(sock: socket.socket, count: int) -> bytes:
    buf = bytearray()
    while len(buf) < count:
        chunk = sock.recv(count - len(buf))
        if not chunk:
            raise ConnectionError("CastV2 peer closed connection")
        buf.extend(chunk)
    return bytes(buf)


def read_framed_cast_message(sock: socket.socket) -> CastMessage:
    header = _recv_exact(sock, 4)
    (length,) = struct.unpack(">I", header)
    if length <= 0 or length > 4 * 1024 * 1024:
        raise ValueError(f"invalid CastV2 frame length: {length}")
    body = _recv_exact(sock, length)
    return CastMessage.decode_protobuf(body)


# ---------------------------------------------------------------------------
# Pure-Python CastV2 Client (CONNECT / LAUNCH / LOAD / SET_VOLUME / STOP)
# ---------------------------------------------------------------------------

class CastV2Client:
    """Lightweight TLS CastV2 controller with zero external dependencies."""

    def __init__(
        self,
        host: str,
        port: int = 8009,
        use_tls: bool = True,
        connect_timeout: float = 6.0,
        sender_id: str = "sender-omarchy",
    ) -> None:
        self.host = host
        self.port = port
        self.use_tls = use_tls
        self.connect_timeout = connect_timeout
        self.sender_id = sender_id

        self._sock: Optional[socket.socket] = None
        self._send_lock = threading.Lock()
        self._req_id = 0
        self._stop_evt = threading.Event()
        self._heartbeat_thread: Optional[threading.Thread] = None
        self.transport_id: Optional[str] = None
        self.session_id: Optional[str] = None

    def _next_req_id(self) -> int:
        self._req_id += 1
        return self._req_id

    def connect(self) -> None:
        raw = socket.create_connection((self.host, self.port), timeout=self.connect_timeout)
        if self.use_tls:
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
            sock: socket.socket = ctx.wrap_socket(raw, server_hostname=self.host)
        else:
            sock = raw
        sock.settimeout(self.connect_timeout)
        self._sock = sock
        self._stop_evt.clear()

        self.send_json("receiver-0", NS_CONNECTION, {"type": "CONNECT"})

    def send_json(self, destination_id: str, namespace: str, payload: dict) -> None:
        msg = CastMessage(
            source_id=self.sender_id,
            destination_id=destination_id,
            namespace=namespace,
            payload_utf8=json.dumps(payload, separators=(",", ":")),
        )
        framed = msg.encode_framed()
        with self._send_lock:
            if not self._sock:
                raise ConnectionError("CastV2 socket not connected")
            self._sock.sendall(framed)

    def _recv_until(
        self,
        predicate: Callable[[CastMessage, Optional[dict]], bool],
        timeout: float = 8.0,
    ) -> Optional[Tuple[CastMessage, Optional[dict]]]:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if not self._sock:
                return None
            remaining = max(0.1, deadline - time.monotonic())
            self._sock.settimeout(remaining)
            try:
                msg = read_framed_cast_message(self._sock)
            except socket.timeout:
                continue
            data = msg.payload_json()
            if msg.namespace == NS_HEARTBEAT and data and data.get("type") == "PING":
                self.send_json(msg.source_id or "receiver-0", NS_HEARTBEAT, {"type": "PONG"})
                continue
            if predicate(msg, data):
                return msg, data
        return None

    def launch_and_load(
        self,
        stream_url: str,
        content_type: str = "audio/mpeg",
        title: str = "Omarchy",
        app_id: str = CAST_DEFAULT_MEDIA_RECEIVER_APP_ID,
        timeout: float = 10.0,
    ) -> bool:
        req_id = self._next_req_id()
        self.send_json("receiver-0", NS_RECEIVER, {
            "type": "LAUNCH",
            "appId": app_id,
            "requestId": req_id,
        })

        def _has_app(msg: CastMessage, data: Optional[dict]) -> bool:
            if msg.namespace != NS_RECEIVER or not data:
                return False
            if data.get("type") != "RECEIVER_STATUS":
                return False
            apps = data.get("status", {}).get("applications") or []
            for app in apps:
                if app.get("appId") == app_id and app.get("transportId"):
                    self.transport_id = app["transportId"]
                    self.session_id = app.get("sessionId")
                    return True
            return False

        matched = self._recv_until(_has_app, timeout=timeout)
        if not matched or not self.transport_id:
            return False

        self.send_json(self.transport_id, NS_CONNECTION, {"type": "CONNECT"})
        load_req = self._next_req_id()
        load_payload = {
            "type": "LOAD",
            "requestId": load_req,
            "autoplay": True,
            "currentTime": 0,
            "media": {
                "contentId": stream_url,
                "streamType": "LIVE",
                "contentType": content_type,
                "metadata": {
                    "metadataType": 3,
                    "title": title,
                    "artist": "Omarchy Audio",
                },
            },
        }
        if self.session_id:
            load_payload["sessionId"] = self.session_id
        self.send_json(self.transport_id, NS_MEDIA, load_payload)

        # Wait briefly for MEDIA_STATUS or LOAD_FAILED acknowledgement
        def _load_ack(msg: CastMessage, data: Optional[dict]) -> bool:
            if msg.namespace != NS_MEDIA or not data:
                return False
            return data.get("type") in ("MEDIA_STATUS", "LOAD_FAILED", "INVALID_REQUEST")

        ack = self._recv_until(_load_ack, timeout=min(5.0, timeout))
        if ack and ack[1] and ack[1].get("type") in ("LOAD_FAILED", "INVALID_REQUEST"):
            LOG.warning("CastV2 LOAD rejected: %s", ack[1])
            return False

        self._start_heartbeat()
        return True

    def set_volume(self, level: Optional[float] = None, muted: Optional[bool] = None) -> None:
        vol: Dict[str, object] = {}
        if level is not None:
            vol["level"] = max(0.0, min(1.0, round(float(level), 3)))
        if muted is not None:
            vol["muted"] = bool(muted)
        if not vol:
            return
        self.send_json("receiver-0", NS_RECEIVER, {
            "type": "SET_VOLUME",
            "volume": vol,
            "requestId": self._next_req_id(),
        })

    def _start_heartbeat(self) -> None:
        if self._heartbeat_thread and self._heartbeat_thread.is_alive():
            return
        self._heartbeat_thread = threading.Thread(
            target=self._heartbeat_loop,
            name="castv2-heartbeat",
            daemon=True,
        )
        self._heartbeat_thread.start()

    def _heartbeat_loop(self) -> None:
        last_ping = time.monotonic()
        while not self._stop_evt.is_set() and self._sock is not None:
            try:
                rlist, _, _ = select.select([self._sock], [], [], 1.0)
            except (OSError, ValueError):
                break
            if self._stop_evt.is_set():
                break
            if rlist:
                try:
                    msg = read_framed_cast_message(self._sock)
                    data = msg.payload_json()
                    if msg.namespace == NS_HEARTBEAT and data and data.get("type") == "PING":
                        self.send_json(msg.source_id or "receiver-0", NS_HEARTBEAT, {"type": "PONG"})
                except Exception:
                    break
            now = time.monotonic()
            if now - last_ping >= 5.0:
                last_ping = now
                try:
                    self.send_json("receiver-0", NS_HEARTBEAT, {"type": "PING"})
                except Exception:
                    break

    def stop_and_close(self) -> None:
        self._stop_evt.set()
        if self._sock:
            try:
                if self.session_id:
                    self.send_json("receiver-0", NS_RECEIVER, {
                        "type": "STOP",
                        "sessionId": self.session_id,
                        "requestId": self._next_req_id(),
                    })
                if self.transport_id:
                    self.send_json(self.transport_id, NS_CONNECTION, {"type": "CLOSE"})
                self.send_json("receiver-0", NS_CONNECTION, {"type": "CLOSE"})
            except Exception:
                pass
            try:
                self._sock.close()
            except Exception:
                pass
            self._sock = None
        if self._heartbeat_thread and self._heartbeat_thread.is_alive():
            self._heartbeat_thread.join(timeout=1.5)
        self.transport_id = None
        self.session_id = None


# ---------------------------------------------------------------------------
# On-demand Local Audio HTTP Streamer
# ---------------------------------------------------------------------------

def detect_local_ip_for(remote_host: str, remote_port: int = 8009) -> str:
    """Determine the local LAN IPv4 address used to reach `remote_host`."""
    family = socket.AF_INET6 if ":" in remote_host else socket.AF_INET
    s = socket.socket(family, socket.SOCK_DGRAM)
    try:
        s.connect((remote_host, remote_port))
        return s.getsockname()[0]
    finally:
        s.close()


def select_encoder_command(sink_name: str) -> Tuple[List[str], str, str]:
    """
    Pick the lightest available live audio encoder capturing `<sink_name>.monitor`.
    Returns (argv, content_type, url_ext).
    """
    monitor = f"{sink_name}.monitor"

    if shutil.which("gst-launch-1.0") and shutil.which("gst-inspect-1.0"):
        def _has_gst(plugin: str) -> bool:
            r = subprocess.run(
                ["gst-inspect-1.0", plugin],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )
            return r.returncode == 0

        src_cmd: Optional[List[str]] = None
        if _has_gst("pulsesrc"):
            src_cmd = ["pulsesrc", f"device={monitor}"]
        elif _has_gst("pipewiresrc"):
            src_cmd = ["pipewiresrc", f"target-object={sink_name}", "stream-properties=p,stream.capture.sink=true"]

        if src_cmd:
            if _has_gst("lamemp3enc"):
                return (
                    [
                        "gst-launch-1.0", "-q",
                        *src_cmd,
                        "!", "audio/x-raw,rate=48000,channels=2",
                        "!", "audioconvert",
                        "!", "lamemp3enc", "target=bitrate", "cbr=true", "bitrate=192", "encoding-engine-quality=fast",
                        "!", "fdsink", "fd=1",
                    ],
                    "audio/mpeg",
                    "mp3",
                )
            if _has_gst("flacenc"):
                return (
                    [
                        "gst-launch-1.0", "-q",
                        *src_cmd,
                        "!", "audio/x-raw,rate=48000,channels=2",
                        "!", "audioconvert",
                        "!", "flacenc", "quality=1", "streamable-subset=true",
                        "!", "fdsink", "fd=1",
                    ],
                    "audio/flac",
                    "flac",
                )

    if shutil.which("ffmpeg"):
        return (
            [
                "ffmpeg", "-hide_banner", "-loglevel", "error",
                "-f", "pulse", "-i", monitor,
                "-ac", "2", "-ar", "48000",
                "-c:a", "libmp3lame", "-b:a", "192k",
                "-f", "mp3", "pipe:1",
            ],
            "audio/mpeg",
            "mp3",
        )

    # Universal zero-plugin fallback: live PCM WAV stream via parec/pw-record
    if shutil.which("pw-record"):
        return (
            [
                "pw-record", "--target", sink_name,
                "-P", "{ stream.capture.sink=true }",
                "--rate", "48000", "--channels", "2", "--format", "s16",
                "-",
            ],
            "audio/wav",
            "wav",
        )

    return (
        ["parec", "--device", monitor, "--rate=48000", "--channels=2", "--format=s16le", "--file-format=wav"],
        "audio/wav",
        "wav",
    )


class _ReusableThreadingHTTPServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


class LiveAudioHTTPServer:
    """
    Ephemeral on-demand HTTP server bound ONLY while actively casting.
    Spawns the audio capture/encoder subprocess lazily when the Chromecast
    opens GET /stream.<ext> and terminates it immediately on close or stop.
    """

    def __init__(
        self,
        bind_ip: str,
        sink_name: str,
        encoder_factory: Optional[Callable[[str], Tuple[List[str], str, str]]] = None,
    ) -> None:
        self.bind_ip = bind_ip
        self.sink_name = sink_name
        factory = encoder_factory or select_encoder_command
        self.encoder_argv, self.content_type, self.ext = factory(sink_name)
        self.stream_path = f"/stream.{self.ext}"
        self._active_procs: List[subprocess.Popen] = []
        self._procs_lock = threading.Lock()
        self._server: Optional[_ReusableThreadingHTTPServer] = None
        self._thread: Optional[threading.Thread] = None
        self.port: int = 0

    def start(self) -> str:
        parent = self

        class _Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, fmt: str, *args: object) -> None:
                LOG.debug("HTTP %s - " + fmt, self.address_string(), *args)

            def _send_headers(self) -> None:
                self.send_response(200)
                self.send_header("Content-Type", parent.content_type)
                self.send_header("Cache-Control", "no-cache, no-store")
                self.send_header("Accept-Ranges", "none")
                self.send_header("Connection", "close")
                self.end_headers()

            def do_HEAD(self) -> None:
                if self.path.split("?", 1)[0] != parent.stream_path:
                    self.send_error(404)
                    return
                self._send_headers()

            def do_GET(self) -> None:
                if self.path.split("?", 1)[0] != parent.stream_path:
                    self.send_error(404)
                    return
                self._send_headers()
                proc: Optional[subprocess.Popen] = None
                try:
                    proc = subprocess.Popen(
                        parent.encoder_argv,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.DEVNULL,
                        bufsize=0,
                    )
                    with parent._procs_lock:
                        parent._active_procs.append(proc)
                    assert proc.stdout is not None
                    while True:
                        chunk = proc.stdout.read(8192)
                        if not chunk:
                            break
                        self.wfile.write(chunk)
                        self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError, OSError):
                    pass
                finally:
                    if proc is not None:
                        parent._terminate_proc(proc)

        self._server = _ReusableThreadingHTTPServer((self.bind_ip, 0), _Handler)
        self.port = self._server.server_address[1]
        self._thread = threading.Thread(
            target=self._server.serve_forever,
            kwargs={"poll_interval": 0.25},
            name="cast-http-stream",
            daemon=True,
        )
        self._thread.start()
        host_fmt = f"[{self.bind_ip}]" if ":" in self.bind_ip else self.bind_ip
        return f"http://{host_fmt}:{self.port}{self.stream_path}"

    def _terminate_proc(self, proc: subprocess.Popen) -> None:
        with self._procs_lock:
            if proc in self._active_procs:
                self._active_procs.remove(proc)
        if proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=1.5)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass

    def stop(self) -> None:
        if self._server:
            try:
                self._server.shutdown()
                self._server.server_close()
            except Exception:
                pass
            self._server = None
        with self._procs_lock:
            procs = list(self._active_procs)
            self._active_procs.clear()
        for proc in procs:
            self._terminate_proc(proc)
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=1.5)


# ---------------------------------------------------------------------------
# Dynamic PipeWire Sink Manager (pactl primary + pw-cli fallback)
# ---------------------------------------------------------------------------

def _escape_pactl_prop(val: str) -> str:
    return val.replace("\\", "\\\\").replace('"', '\\"')


class PipeWireSinkManager:
    """Creates and tears down per-device PipeWire null sinks dynamically."""

    def __init__(self) -> None:
        self._sinks: Dict[str, str] = {}   # sink_name -> module_id (or pw node id)
        self._lock = threading.Lock()
        self._use_pactl = shutil.which("pactl") is not None

    @property
    def active_sinks(self) -> Dict[str, str]:
        with self._lock:
            return dict(self._sinks)

    def cleanup_orphaned_sinks(self) -> int:
        """Unload any leftover `omarchy.cast.*` null sinks from a prior crash."""
        if not self._use_pactl:
            return 0
        removed = 0
        res = subprocess.run(
            ["pactl", "list", "short", "modules"],
            capture_output=True,
            text=True,
            check=False,
        )
        if res.returncode != 0:
            return 0
        for line in res.stdout.splitlines():
            cols = line.split("\t")
            if len(cols) >= 3 and cols[1] == "module-null-sink" and f"sink_name={SINK_PREFIX}" in cols[2]:
                mod_id = cols[0].strip()
                subprocess.run(["pactl", "unload-module", mod_id], check=False, stderr=subprocess.DEVNULL)
                removed += 1
        return removed

    def create_sink(self, device: CastDevice) -> Optional[str]:
        with self._lock:
            if device.sink_name in self._sinks:
                return self._sinks[device.sink_name]

        if self._use_pactl:
            props = " ".join([
                f'node.name="{_escape_pactl_prop(device.sink_name)}"',
                f'node.nick="{_escape_pactl_prop(device.friendly_name)}"',
                f'node.description="{_escape_pactl_prop(device.description)}"',
                f'device.description="{_escape_pactl_prop(device.description)}"',
                'media.class="Audio/Sink"',
                'device.icon-name="audio-speakers-symbolic"',
                'priority.session="450"',
                'omarchy.cast.protocol="chromecast"',
                f'omarchy.cast.host="{_escape_pactl_prop(device.host)}"',
                f'omarchy.cast.port="{device.port}"',
            ])
            cmd = [
                "pactl", "load-module", "module-null-sink",
                f"sink_name={device.sink_name}",
                "rate=48000",
                "channels=2",
                "format=s16le",
                f"sink_properties={props}",
            ]
            res = subprocess.run(cmd, capture_output=True, text=True, check=False)
            if res.returncode != 0:
                LOG.error("Failed to create null sink for %s: %s", device.friendly_name, res.stderr.strip())
                return None
            handle = res.stdout.strip()
        elif shutil.which("pw-cli"):
            props_str = (
                f'factory.name=support.null-audio-sink '
                f'node.name="{_escape_pactl_prop(device.sink_name)}" '
                f'node.nick="{_escape_pactl_prop(device.friendly_name)}" '
                f'node.description="{_escape_pactl_prop(device.description)}" '
                f'device.description="{_escape_pactl_prop(device.description)}" '
                f'media.class="Audio/Sink" object.linger=false '
                f'audio.position=[FL FR] audio.rate=48000'
            )
            res = subprocess.run(
                ["pw-cli", "create-node", "adapter", props_str],
                capture_output=True,
                text=True,
                check=False,
            )
            if res.returncode != 0:
                LOG.error("pw-cli create-node failed for %s: %s", device.friendly_name, res.stderr.strip())
                return None
            m = re.search(r"id\s+(\d+)", res.stdout)
            handle = f"pw:{m.group(1)}" if m else "pw:unknown"
        else:
            LOG.error("Neither pactl nor pw-cli found; cannot create PipeWire sink")
            return None

        with self._lock:
            self._sinks[device.sink_name] = handle
        LOG.info("Created PipeWire sink %s (%s) [handle=%s]", device.sink_name, device.description, handle)
        return handle

    def remove_sink(self, sink_name: str) -> bool:
        with self._lock:
            handle = self._sinks.pop(sink_name, None)
        if not handle:
            return False
        if handle.startswith("pw:"):
            node_id = handle.split(":", 1)[1]
            if node_id.isdigit() and shutil.which("pw-cli"):
                subprocess.run(["pw-cli", "destroy", node_id], check=False, stderr=subprocess.DEVNULL)
        elif self._use_pactl:
            subprocess.run(["pactl", "unload-module", handle], check=False, stderr=subprocess.DEVNULL)
        LOG.info("Removed PipeWire sink %s [handle=%s]", sink_name, handle)
        return True

    def remove_all(self) -> None:
        for sink_name in list(self.active_sinks.keys()):
            self.remove_sink(sink_name)

    def get_default_sink(self) -> Optional[str]:
        if not self._use_pactl:
            return None
        res = subprocess.run(["pactl", "get-default-sink"], capture_output=True, text=True, check=False)
        if res.returncode == 0:
            name = res.stdout.strip()
            if name:
                return name
        res = subprocess.run(["pactl", "info"], capture_output=True, text=True, check=False)
        if res.returncode == 0:
            for line in res.stdout.splitlines():
                if line.startswith("Default Sink:"):
                    return line.split(":", 1)[1].strip()
        return None

    def get_sink_volume(self, sink_name: str) -> Tuple[Optional[float], Optional[bool]]:
        if not self._use_pactl:
            return None, None
        level: Optional[float] = None
        muted: Optional[bool] = None
        vres = subprocess.run(["pactl", "get-sink-volume", sink_name], capture_output=True, text=True, check=False)
        if vres.returncode == 0:
            m = re.search(r"(\d+)%", vres.stdout)
            if m:
                level = max(0.0, min(1.0, int(m.group(1)) / 100.0))
        mres = subprocess.run(["pactl", "get-sink-mute", sink_name], capture_output=True, text=True, check=False)
        if mres.returncode == 0:
            muted = "yes" in mres.stdout.lower()
        return level, muted


# ---------------------------------------------------------------------------
# Bridge Orchestrator (Discovery + Sink Lifecycle + On-Demand Streaming)
# ---------------------------------------------------------------------------

class ActiveCastSession:
    """Encapsulates one active Chromecast streaming session (HTTP + CastV2)."""

    def __init__(
        self,
        device: CastDevice,
        backend: str = "auto",
        use_tls: bool = True,
        client_factory: Optional[Callable[[CastDevice], CastV2Client]] = None,
        encoder_factory: Optional[Callable[[str], Tuple[List[str], str, str]]] = None,
    ) -> None:
        self.device = device
        self.backend = backend
        self.use_tls = use_tls
        self._client_factory = client_factory
        self._encoder_factory = encoder_factory

        self._http: Optional[LiveAudioHTTPServer] = None
        self._client: Optional[CastV2Client] = None
        self._pychromecast_obj = None
        self._last_vol: Tuple[Optional[float], Optional[bool]] = (None, None)

    def start(self) -> bool:
        local_ip = detect_local_ip_for(self.device.host, self.device.port)
        self._http = LiveAudioHTTPServer(
            bind_ip=local_ip,
            sink_name=self.device.sink_name,
            encoder_factory=self._encoder_factory,
        )
        stream_url = self._http.start()
        LOG.info("Started live stream %s (%s) for %s", stream_url, self._http.content_type, self.device.friendly_name)

        if self.backend == "pychromecast" and self._try_start_pychromecast(stream_url, self._http.content_type):
            return True

        try:
            client = (
                self._client_factory(self.device)
                if self._client_factory
                else CastV2Client(self.device.host, self.device.port, use_tls=self.use_tls)
            )
            client.connect()
            ok = client.launch_and_load(
                stream_url=stream_url,
                content_type=self._http.content_type,
                title="Omarchy",
            )
            if not ok:
                client.stop_and_close()
                self._http.stop()
                self._http = None
                return False
            self._client = client
            LOG.info("Chromecast playback active on %s (%s:%d)", self.device.friendly_name, self.device.host, self.device.port)
            return True
        except Exception as exc:
            LOG.error("Failed to start CastV2 session for %s: %s", self.device.friendly_name, exc)
            self.stop()
            return False

    def _try_start_pychromecast(self, stream_url: str, content_type: str) -> bool:
        try:
            import pychromecast  # type: ignore
        except ImportError:
            return False
        try:
            cast = pychromecast.Chromecast(self.device.host, port=self.device.port)
            cast.wait(timeout=8.0)
            cast.media_controller.play_media(stream_url, content_type, title="Omarchy", stream_type="LIVE")
            cast.media_controller.block_until_active(timeout=8.0)
            self._pychromecast_obj = cast
            return True
        except Exception as exc:
            LOG.warning("pychromecast backend failed (%s); falling back to native CastV2", exc)
            return False

    def sync_volume(self, level: Optional[float], muted: Optional[bool]) -> None:
        if (level, muted) == self._last_vol:
            return
        self._last_vol = (level, muted)
        if self._pychromecast_obj is not None:
            try:
                if level is not None:
                    self._pychromecast_obj.set_volume(level)
                if muted is not None:
                    self._pychromecast_obj.set_volume_muted(muted)
            except Exception as exc:
                LOG.debug("pychromecast volume sync error: %s", exc)
            return
        if self._client is not None:
            try:
                self._client.set_volume(level=level, muted=muted)
            except Exception as exc:
                LOG.debug("CastV2 volume sync error: %s", exc)

    def stop(self) -> None:
        if self._pychromecast_obj is not None:
            try:
                self._pychromecast_obj.quit_app()
                self._pychromecast_obj.disconnect(timeout=2.0)
            except Exception:
                pass
            self._pychromecast_obj = None
        if self._client is not None:
            self._client.stop_and_close()
            self._client = None
        if self._http is not None:
            self._http.stop()
            self._http = None
        LOG.info("Stopped Chromecast session for %s", self.device.friendly_name)


class CastBridgeDaemon:
    """Coordinates mDNS discovery, dynamic PipeWire sinks, and on-demand casting."""

    def __init__(
        self,
        sink_mgr: Optional[PipeWireSinkManager] = None,
        backend: str = "auto",
        use_tls: bool = True,
        client_factory: Optional[Callable[[CastDevice], CastV2Client]] = None,
        encoder_factory: Optional[Callable[[str], Tuple[List[str], str, str]]] = None,
    ) -> None:
        self.sink_mgr = sink_mgr or PipeWireSinkManager()
        self.backend = backend
        self.use_tls = use_tls
        self._client_factory = client_factory
        self._encoder_factory = encoder_factory

        self._lock = threading.RLock()
        self._stop_evt = threading.Event()
        # service_key -> {(iface, proto): CastDevice}
        self._endpoints: Dict[str, Dict[Tuple[str, str], CastDevice]] = {}
        # sink_name -> active CastDevice
        self._devices_by_sink: Dict[str, CastDevice] = {}
        self._active_session: Optional[ActiveCastSession] = None
        self._subprocs: List[subprocess.Popen] = []

    def _pick_preferred_device(self, entries: Dict[Tuple[str, str], CastDevice]) -> Optional[CastDevice]:
        if not entries:
            return None
        # Prefer IPv4 over IPv6 for CastV2 TCP 8009 reliability
        for (_, proto), dev in entries.items():
            if proto.upper() == "IPV4":
                return dev
        return next(iter(entries.values()))

    def handle_mdns_event(self, event: Tuple[str, object]) -> None:
        kind, payload = event
        with self._lock:
            if kind == "add":
                assert isinstance(payload, CastDevice)
                device = payload
                if not device.is_audio_capable:
                    LOG.debug("Ignoring non-audio Cast device %s (ca=%s)", device.friendly_name, device.capabilities)
                    return
                bucket = self._endpoints.setdefault(device.service_key, {})
                bucket[(device.interface, device.protocol)] = device
                chosen = self._pick_preferred_device(bucket)
                if chosen is None:
                    return
                existing = self._devices_by_sink.get(chosen.sink_name)
                if existing is None:
                    if self.sink_mgr.create_sink(chosen) is not None:
                        self._devices_by_sink[chosen.sink_name] = chosen
                else:
                    # Update address/port metadata if IPv4 replaces IPv6 or port changed
                    self._devices_by_sink[chosen.sink_name] = chosen

            elif kind == "remove":
                iface, proto, service_name = payload  # type: ignore[misc]
                bucket = self._endpoints.get(service_name)
                if not bucket:
                    return
                removed_dev = bucket.pop((iface, proto), None)
                if not bucket:
                    self._endpoints.pop(service_name, None)
                    if removed_dev is not None:
                        self._remove_device_sink(removed_dev.sink_name)
                else:
                    chosen = self._pick_preferred_device(bucket)
                    if chosen is not None:
                        self._devices_by_sink[chosen.sink_name] = chosen

    def _remove_device_sink(self, sink_name: str) -> None:
        if self._active_session and self._active_session.device.sink_name == sink_name:
            self._active_session.stop()
            self._active_session = None
        self._devices_by_sink.pop(sink_name, None)
        self.sink_mgr.remove_sink(sink_name)

    def handle_default_sink_change(self, default_sink: Optional[str]) -> None:
        with self._lock:
            if self._active_session is not None:
                if default_sink == self._active_session.device.sink_name:
                    return
                # Switched away (e.g. back to internal speakers)
                self._active_session.stop()
                self._active_session = None

            if not default_sink or not default_sink.startswith(SINK_PREFIX):
                return

            device = self._devices_by_sink.get(default_sink)
            if device is None:
                LOG.debug("Default sink %s is not a known Cast device", default_sink)
                return

            session = ActiveCastSession(
                device=device,
                backend=self.backend,
                use_tls=self.use_tls,
                client_factory=self._client_factory,
                encoder_factory=self._encoder_factory,
            )
            if session.start():
                self._active_session = session
                level, muted = self.sink_mgr.get_sink_volume(default_sink)
                if level is not None or muted is not None:
                    session.sync_volume(level, muted)

    def handle_sink_volume_change(self) -> None:
        with self._lock:
            if self._active_session is None:
                return
            sink_name = self._active_session.device.sink_name
            level, muted = self.sink_mgr.get_sink_volume(sink_name)
            if level is not None or muted is not None:
                self._active_session.sync_volume(level, muted)

    def _avahi_watch_loop(self) -> None:
        while not self._stop_evt.is_set():
            if not shutil.which("avahi-browse"):
                LOG.error("avahi-browse not found; waiting 15s before retry")
                self._stop_evt.wait(15.0)
                continue
            proc = subprocess.Popen(
                ["avahi-browse", "-r", "-p", "_googlecast._tcp"],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                bufsize=1,
            )
            self._subprocs.append(proc)
            assert proc.stdout is not None
            try:
                for line in proc.stdout:
                    if self._stop_evt.is_set():
                        break
                    parsed = parse_avahi_line(line)
                    if parsed is not None:
                        self.handle_mdns_event(parsed)
            finally:
                if proc in self._subprocs:
                    self._subprocs.remove(proc)
                if proc.poll() is None:
                    proc.terminate()
                proc.wait(timeout=2.0)
            if not self._stop_evt.is_set():
                LOG.warning("avahi-browse exited (rc=%s); restarting in 5s", proc.returncode)
                self._stop_evt.wait(5.0)

    def _pactl_watch_loop(self) -> None:
        while not self._stop_evt.is_set():
            if not shutil.which("pactl"):
                LOG.warning("pactl not found; default-sink watcher inactive")
                self._stop_evt.wait(15.0)
                continue
            # Check initial default sink once
            self.handle_default_sink_change(self.sink_mgr.get_default_sink())

            proc = subprocess.Popen(
                ["pactl", "subscribe"],
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                bufsize=1,
            )
            self._subprocs.append(proc)
            assert proc.stdout is not None
            try:
                for line in proc.stdout:
                    if self._stop_evt.is_set():
                        break
                    if "on server" in line:
                        self.handle_default_sink_change(self.sink_mgr.get_default_sink())
                    elif "Event 'change' on sink" in line:
                        self.handle_sink_volume_change()
            finally:
                if proc in self._subprocs:
                    self._subprocs.remove(proc)
                if proc.poll() is None:
                    proc.terminate()
                proc.wait(timeout=2.0)
            if not self._stop_evt.is_set():
                LOG.warning("pactl subscribe exited (rc=%s); restarting in 5s", proc.returncode)
                self._stop_evt.wait(5.0)

    def run_forever(self) -> None:
        orphans = self.sink_mgr.cleanup_orphaned_sinks()
        if orphans:
            LOG.info("Cleaned up %d orphaned %s* sink(s)", orphans, SINK_PREFIX)

        t_avahi = threading.Thread(target=self._avahi_watch_loop, name="avahi-watch", daemon=True)
        t_pactl = threading.Thread(target=self._pactl_watch_loop, name="pactl-watch", daemon=True)
        t_avahi.start()
        t_pactl.start()

        LOG.info("omarchy-cast-bridge running (zero-idle mode; 0 sinks until LAN Chromecast appears)")
        try:
            while not self._stop_evt.is_set():
                self._stop_evt.wait(1.0)
        finally:
            self.shutdown()

    def shutdown(self) -> None:
        self._stop_evt.set()
        for proc in list(self._subprocs):
            if proc.poll() is None:
                try:
                    proc.terminate()
                except Exception:
                    pass
        with self._lock:
            if self._active_session is not None:
                self._active_session.stop()
                self._active_session = None
            self._devices_by_sink.clear()
            self._endpoints.clear()
            self.sink_mgr.remove_all()


# ---------------------------------------------------------------------------
# Offline Self-Test Suite (Runs cleanly on macOS & Linux)
# ---------------------------------------------------------------------------

class _MockSinkManager(PipeWireSinkManager):
    def __init__(self) -> None:
        super().__init__()
        self._next_id = 100
        self.created_devices: List[CastDevice] = []
        self.removed_sinks: List[str] = []
        self.mock_volume: Tuple[float, bool] = (0.65, False)

    def cleanup_orphaned_sinks(self) -> int:
        return 0

    def create_sink(self, device: CastDevice) -> Optional[str]:
        with self._lock:
            if device.sink_name in self._sinks:
                return self._sinks[device.sink_name]
            self._next_id += 1
            handle = str(self._next_id)
            self._sinks[device.sink_name] = handle
            self.created_devices.append(device)
            return handle

    def remove_sink(self, sink_name: str) -> bool:
        with self._lock:
            if sink_name not in self._sinks:
                return False
            self._sinks.pop(sink_name)
            self.removed_sinks.append(sink_name)
            return True

    def get_sink_volume(self, sink_name: str) -> Tuple[Optional[float], Optional[bool]]:
        return self.mock_volume


def _start_mock_castv2_server() -> Tuple[socket.socket, int, List[Tuple[str, dict]], threading.Event]:
    received: List[Tuple[str, dict]] = []
    stop_evt = threading.Event()
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", 0))
    srv.listen(2)
    srv.settimeout(0.5)
    port = srv.getsockname()[1]

    def _serve() -> None:
        while not stop_evt.is_set():
            try:
                conn, _ = srv.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            conn.settimeout(2.0)
            try:
                while not stop_evt.is_set():
                    msg = read_framed_cast_message(conn)
                    data = msg.payload_json() or {}
                    received.append((msg.namespace, data))
                    mtype = data.get("type")
                    if mtype == "LAUNCH":
                        reply = CastMessage(
                            source_id="receiver-0",
                            destination_id=msg.source_id,
                            namespace=NS_RECEIVER,
                            payload_utf8=json.dumps({
                                "type": "RECEIVER_STATUS",
                                "requestId": data.get("requestId", 1),
                                "status": {
                                    "applications": [{
                                        "appId": data.get("appId"),
                                        "sessionId": "sess-test-42",
                                        "transportId": "web-test-42",
                                    }]
                                },
                            }),
                        )
                        conn.sendall(reply.encode_framed())
                    elif mtype == "LOAD":
                        reply = CastMessage(
                            source_id="web-test-42",
                            destination_id=msg.source_id,
                            namespace=NS_MEDIA,
                            payload_utf8=json.dumps({
                                "type": "MEDIA_STATUS",
                                "requestId": data.get("requestId", 2),
                                "status": [{"playerState": "BUFFERING"}],
                            }),
                        )
                        conn.sendall(reply.encode_framed())
                    elif mtype == "PING":
                        reply = CastMessage(
                            source_id="receiver-0",
                            destination_id=msg.source_id,
                            namespace=NS_HEARTBEAT,
                            payload_utf8=json.dumps({"type": "PONG"}),
                        )
                        conn.sendall(reply.encode_framed())
                    elif mtype == "CLOSE" and msg.destination_id == "receiver-0":
                        break
            except Exception:
                pass
            finally:
                try:
                    conn.close()
                except Exception:
                    pass
        try:
            srv.close()
        except Exception:
            pass

    threading.Thread(target=_serve, name="mock-castv2", daemon=True).start()
    return srv, port, received, stop_evt


def run_self_test() -> int:
    print("[self-test] 1/5 Testing Avahi mDNS parsing, octal unescaping, and audio filtering...")
    line_speaker = (
        r'=;wlan0;IPv4;Nest\032Audio\032-\032Living\032Room;_googlecast._tcp;local;'
        r'nest-living.local;192.168.1.42;8009;'
        r'"id=a1b2c3d4e5f6" "fn=Living\032Room\032Speaker" "md=Nest\032Audio" "ca=2052" "st=0"'
    )
    ev = parse_avahi_line(line_speaker)
    assert ev is not None and ev[0] == "add", f"expected add, got {ev}"
    dev = ev[1]
    assert isinstance(dev, CastDevice)
    assert dev.friendly_name == "Living Room Speaker", f"got {dev.friendly_name!r}"
    assert dev.model == "Nest Audio", f"got {dev.model!r}"
    assert dev.sink_name == "omarchy.cast.a1b2c3d4e5f6", f"got {dev.sink_name!r}"
    assert dev.description == "Chromecast · Living Room Speaker", f"got {dev.description!r}"
    assert dev.is_audio_capable is True

    # Video-only / non-audio device (ca=1 -> CAP_VIDEO_OUT only, no CAP_AUDIO_OUT)
    line_noaudio = (
        '=;wlan0;IPv4;DisplayOnly;_googlecast._tcp;local;disp.local;192.168.1.99;8009;'
        '"id=deadbeef" "fn=Signage" "md=Display" "ca=1"'
    )
    ev_noaudio = parse_avahi_line(line_noaudio)
    assert ev_noaudio is not None and isinstance(ev_noaudio[1], CastDevice)
    assert ev_noaudio[1].is_audio_capable is False

    # Speaker group (ca=32 -> CAP_MULTIZONE_GROUP)
    line_group = (
        '=;wlan0;IPv4;Downstairs-Group;_googlecast._tcp;local;grp.local;192.168.1.50;32101;'
        '"id=grp_01" "fn=All\032Speakers" "md=Google\032Cast\032Group" "ca=32"'
    )
    ev_group = parse_avahi_line(line_group)
    assert ev_group is not None and isinstance(ev_group[1], CastDevice)
    assert ev_group[1].is_audio_capable is True and ev_group[1].port == 32101

    # Removal event
    line_rm = r'-;wlan0;IPv4;Nest\032Audio\032-\032Living\032Room;_googlecast._tcp;local'
    ev_rm = parse_avahi_line(line_rm)
    assert ev_rm == ("remove", ("wlan0", "IPv4", "Nest Audio - Living Room"))

    print("[self-test] 2/5 Testing sink name sanitization...")
    assert sanitize_sink_id("Living Room (Nest) #1!") == "living_room_nest_1"
    assert sanitize_sink_id("   ") == "device"
    assert len(sanitize_sink_id("x" * 100)) == 40

    print("[self-test] 3/5 Testing CastV2 protobuf wire encode/decode & framing...")
    orig = CastMessage(
        source_id="sender-omarchy",
        destination_id="receiver-0",
        namespace=NS_RECEIVER,
        payload_utf8=json.dumps({"type": "LAUNCH", "appId": CAST_DEFAULT_MEDIA_RECEIVER_APP_ID, "requestId": 1}),
    )
    raw_pb = orig.encode_protobuf()
    # Field 1 varint tag is (1<<3)|0 = 0x08 followed by 0x00 (CASTV2_1_0)
    assert raw_pb[:2] == b"\x08\x00", f"unexpected protobuf prefix: {raw_pb[:4]!r}"
    framed = orig.encode_framed()
    (frame_len,) = struct.unpack(">I", framed[:4])
    assert frame_len == len(raw_pb)
    decoded = CastMessage.decode_protobuf(framed[4:])
    assert decoded.protocol_version == 0
    assert decoded.source_id == orig.source_id
    assert decoded.destination_id == orig.destination_id
    assert decoded.namespace == orig.namespace
    assert decoded.payload_type == 0
    assert decoded.payload_json() == orig.payload_json()

    # Binary payload round-trip
    bin_msg = CastMessage(
        source_id="s1",
        destination_id="d1",
        namespace="urn:x-cast:com.google.cast.tp.deviceauth",
        payload_binary=b"\x00\x01\xfe\xffhello",
    )
    dec_bin = CastMessage.decode_protobuf(bin_msg.encode_protobuf())
    assert dec_bin.payload_type == 1 and dec_bin.payload_binary == b"\x00\x01\xfe\xffhello"

    print("[self-test] 4/5 Testing zero-clutter lifecycle & CastV2 session over loopback...")
    _srv, mock_port, received, srv_stop = _start_mock_castv2_server()
    mock_sinks = _MockSinkManager()
    daemon = CastBridgeDaemon(
        sink_mgr=mock_sinks,
        backend="native",
        use_tls=False,
        encoder_factory=lambda _sink: ([sys.executable, "-c", "import sys; sys.stdout.buffer.write(b'ID3\\x03\\x00')"], "audio/mpeg", "mp3"),
    )

    try:
        # Zero devices => zero sinks
        assert len(mock_sinks.active_sinks) == 0

        # Non-audio device ignored => still zero sinks
        daemon.handle_mdns_event(ev_noaudio)
        assert len(mock_sinks.active_sinks) == 0

        # Add real audio Chromecast pointing to mock loopback server
        local_dev = CastDevice(
            service_key="Kitchen-Mini",
            device_id="kitchen_mini_01",
            friendly_name="Kitchen Speaker",
            model="Nest Mini",
            host="127.0.0.1",
            port=mock_port,
            capabilities=CAP_AUDIO_OUT,
            interface="wlan0",
            protocol="IPv4",
        )
        daemon.handle_mdns_event(("add", local_dev))
        assert list(mock_sinks.active_sinks.keys()) == ["omarchy.cast.kitchen_mini_01"]

        # Switching to internal speakers does NOT start casting
        daemon.handle_default_sink_change("alsa_output.platform-sound.HiFi__Speaker__sink")
        assert daemon._active_session is None

        # Selecting Chromecast sink starts HTTP + CastV2 CONNECT/LAUNCH/LOAD/SET_VOLUME
        daemon.handle_default_sink_change("omarchy.cast.kitchen_mini_01")
        assert daemon._active_session is not None
        assert daemon._active_session._http is not None
        assert daemon._active_session._http.port > 0

        # Verify volume sync sends updated SET_VOLUME
        mock_sinks.mock_volume = (0.42, False)
        daemon.handle_sink_volume_change()

        # Verify HTTP stream responds 200 OK with expected audio/mpeg bytes
        import urllib.request
        url = f"http://127.0.0.1:{daemon._active_session._http.port}/stream.mp3"
        with urllib.request.urlopen(url, timeout=3.0) as resp:
            assert resp.status == 200
            assert resp.headers.get("Content-Type") == "audio/mpeg"
            body = resp.read(5)
            assert body == b"ID3\x03\x00", f"unexpected stream bytes: {body!r}"

        # Switching back to iPad Speakers stops CastV2 + HTTP immediately
        daemon.handle_default_sink_change("alsa_output.platform-sound.HiFi__Speaker__sink")
        assert daemon._active_session is None
        time.sleep(0.15)

        msg_types = [payload.get("type") for _, payload in received]
        for expected in ("CONNECT", "LAUNCH", "LOAD", "SET_VOLUME", "STOP", "CLOSE"):
            assert expected in msg_types, f"missing CastV2 message {expected!r} in {msg_types}"

        # Verify LOAD payload carries LIVE stream URL
        load_msgs = [p for ns, p in received if ns == NS_MEDIA and p.get("type") == "LOAD"]
        assert len(load_msgs) == 1
        assert load_msgs[0]["media"]["streamType"] == "LIVE"
        assert load_msgs[0]["media"]["contentType"] == "audio/mpeg"
        assert "/stream.mp3" in load_msgs[0]["media"]["contentId"]

        print("[self-test] 5/5 Testing mDNS removal & clean daemon shutdown...")
        daemon.handle_mdns_event(("remove", ("wlan0", "IPv4", "Kitchen-Mini")))
        assert len(mock_sinks.active_sinks) == 0
        assert "omarchy.cast.kitchen_mini_01" in mock_sinks.removed_sinks

        # Re-add and verify shutdown cleans up all remaining sinks
        daemon.handle_mdns_event(("add", local_dev))
        assert len(mock_sinks.active_sinks) == 1
        daemon.shutdown()
        assert len(mock_sinks.active_sinks) == 0
    finally:
        srv_stop.set()

    print("[self-test] ALL 5 CHECKS PASSED.")
    return 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Omarchy Chromecast Audio Outgoing Bridge")
    parser.add_argument("--self-test", action="store_true", help="Run offline unit & loopback lifecycle tests")
    parser.add_argument(
        "--backend",
        choices=("auto", "native", "pychromecast"),
        default="auto",
        help="CastV2 sender backend (default: auto -> lightweight native pure-Python)",
    )
    parser.add_argument("--verbose", "-v", action="store_true", help="Enable debug logging")
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )

    if args.self_test:
        return run_self_test()

    daemon = CastBridgeDaemon(backend=args.backend)

    def _on_signal(signum: int, _frame: object) -> None:
        LOG.info("Received signal %d; shutting down cleanly", signum)
        daemon._stop_evt.set()

    signal.signal(signal.SIGTERM, _on_signal)
    signal.signal(signal.SIGINT, _on_signal)

    daemon.run_forever()
    return 0


if __name__ == "__main__":
    sys.exit(main())
