"""GUI 與既有網路引擎（main.P2PChatNode）之間的橋接層。"""

import base64
import json
import os
from pathlib import Path
import queue
import socket
import struct
import sys
import threading
import time
from collections.abc import Callable
from datetime import datetime

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from PySide6.QtCore import QFile, QIODevice, QThread, Signal
from PySide6.QtGui import QImage, QImageReader

from core.models import ChatItem, SessionConfig
from network.dual_socket import PeerEndpoint, parse_endpoint
from protocol.packet import Packet, PacketType
from ui.cli import TerminalUI

AVATAR_CACHE_DIR = Path(".avatar_cache")
IMAGE_CACHE_DIR = Path(".image_cache")
PROFILE_MSG_PREFIX = "\x00__P2P_PROFILE__\x00"

MAX_IMAGE_BYTES = 10 * 1024 * 1024  # 圖片與頭像共用上限：10 MB
IMAGE_CHUNK_DATA_SIZE = 960         # 單塊原始資料大小（加密＋標頭後約 1022B，低於 1100B UDP 上限）
IMAGE_WINDOW_SIZE = 24              # 滑動視窗大小（同時在途最多 24 塊，避免溢位 OS UDP 緩衝區）
IMAGE_ACK_TIMEOUT = 0.20            # 單塊重傳逾時（秒）
IMAGE_MAX_RETRIES = 30              # 單塊最大重試次數


def _now_hhmm() -> str:
    return datetime.now().strftime("%H:%M")


def _load_source_image(image_path: str) -> QImage:
    """同時支援依副檔名與依檔案標頭自動辨識格式載入圖片。"""
    img = QImage(image_path)
    if not img.isNull():
        return img

    qf = QFile(image_path)
    if qf.open(QIODevice.OpenModeFlag.ReadOnly):
        reader = QImageReader()
        reader.setDecideFormatFromContent(True)
        reader.setAutoTransform(True)
        reader.setDevice(qf)
        img = reader.read()
        qf.close()
    return img


def _detect_image_ext(image_path: Path) -> str:
    """依檔案實際標頭辨識副檔名，失敗時退回原副檔名。"""
    qf = QFile(str(image_path))
    if qf.open(QIODevice.OpenModeFlag.ReadOnly):
        fmt = bytes(QImageReader.imageFormat(qf)).decode("ascii", errors="ignore").lower()
        qf.close()
        if fmt in ("jpeg", "jpg"):
            return "jpg"
        if fmt in ("png", "webp", "gif", "bmp"):
            return fmt
    suffix = image_path.suffix.lstrip(".").lower()
    return suffix if suffix in ("png", "jpg", "jpeg", "webp", "gif", "bmp") else "png"


def _clear_peer_avatar_cache(sender_hex: str) -> None:
    """清除指定節點的本地頭像快取（當對方恢復預設頭像或更新頭像前呼叫）。"""
    for old_ext in ("webp", "png", "jpg", "jpeg", "gif", "bmp", "img"):
        old_file = AVATAR_CACHE_DIR / f"{sender_hex}.{old_ext}"
        if old_file.exists():
            try:
                old_file.unlink()
            except OSError:
                pass


def _load_p2p_node_class():
    """延遲取得 P2PChatNode，避免循環匯入。"""
    import __main__

    node_cls = getattr(__main__, "P2PChatNode", None)
    if node_cls is not None:
        return node_cls
    from main import P2PChatNode

    return P2PChatNode


class _WorkerUI(TerminalUI):
    """GUI 模式的介面替身：不讀 stdin，指令來源改為佇列。"""

    def __init__(
        self,
        commands: "queue.Queue[tuple[str, object]]",
        node,
        avatar_path_holder: dict[str, str],
        sync_profile_cb: Callable[[bool, bool], None],
        send_text_cb: Callable[[str], None],
        send_image_cb: Callable[[str], None],
    ) -> None:
        super().__init__()
        self._commands = commands
        self._node = node
        self._avatar_path_holder = avatar_path_holder
        self._sync_profile_cb = sync_profile_cb
        self._send_text_cb = send_text_cb
        self._send_image_cb = send_image_cb

    def start(self) -> None:
        return

    def print_chat(self, sender_name: str, text: str, total_chunks: int = 1) -> None:
        if text.startswith(PROFILE_MSG_PREFIX):
            return
        super().print_chat(sender_name, text, total_chunks)

    def poll_commands(self) -> list[str]:
        commands: list[str] = []
        while True:
            try:
                kind, payload = self._commands.get_nowait()
            except queue.Empty:
                break
            if kind == "send":
                # 直接走加密廣播通道，不經 CLI 指令解析，因此輸入 / 開頭也會當作純文字送出
                self._send_text_cb(str(payload))
            elif kind == "send_image":
                self._send_image_cb(str(payload))
            elif kind == "connect":
                commands.append(f"/connect {payload}")
            elif kind == "nickname":
                name = str(payload).strip()
                if name:
                    self._node.name = name
                    self._node._send_discover()
                    self._sync_profile_cb(False, False)
            elif kind == "profile":
                new_name, new_avatar_path = payload  # type: ignore[misc]
                name = str(new_name).strip()
                if name:
                    self._node.name = name
                self._avatar_path_holder["path"] = str(new_avatar_path or "").strip()
                self._node._send_discover()
                self._sync_profile_cb(False, True)
            elif kind == "leave":
                commands.append("/quit")
        return commands


def _wire_node(
    node,
    *,
    on_chat: Callable[[ChatItem], None],
    on_notice: Callable[[str], None],
    on_error: Callable[[str], None],
    commands: "queue.Queue[tuple[str, object]]",
    initial_target: PeerEndpoint | None,
    initial_avatar_path: str,
    max_message_chars: int,
    max_message_bytes: int,
) -> None:
    """為 P2PChatNode 掛載 GUI 介面，並透過 IMAGE_CHUNK 滑動視窗同步大尺寸頭像與圖片。"""
    avatar_path_holder = {"path": (initial_avatar_path or "").strip()}
    local_img_key = os.urandom(32)
    peer_img_keys: dict[bytes, bytes] = {}
    state_lock = threading.Lock()

    # 進行中的外送圖片/頭像 ACK 追蹤：img_id -> set[int]
    outgoing_acked: dict[bytes, set[int]] = {}
    outgoing_events: dict[bytes, threading.Event] = {}

    # 進行中的接收圖片/頭像重組表：(sender_id, img_id) -> dict
    incoming_images: dict[tuple[bytes, bytes], dict] = {}

    original_broadcast = node._broadcast_encrypted_message

    def _send_binary_via_image_channel(
        peer_id: bytes,
        endpoint: PeerEndpoint,
        img_id: bytes,
        tag_ext: str,
        raw_bytes: bytes,
        silent_on_missing_key: bool = False,
    ) -> bool:
        for _ in range(15):
            with state_lock:
                key = peer_img_keys.get(peer_id)
            if key is not None:
                break
            send_profile_sync(request_reply=True, push_avatar=False)
            time.sleep(0.1)
        else:
            if not silent_on_missing_key:
                on_error(f"尚未完成與 {node.room.get_peer_name(peer_id)} 的加密金鑰交換，請稍後再試。")
            return False

        aes = AESGCM(key)
        ext_bytes = tag_ext.encode("utf-8")[:24]
        total_chunks = max(1, (len(raw_bytes) + IMAGE_CHUNK_DATA_SIZE - 1) // IMAGE_CHUNK_DATA_SIZE)

        packed_chunks: list[bytes] = []
        for idx in range(total_chunks):
            slice_data = raw_bytes[idx * IMAGE_CHUNK_DATA_SIZE : (idx + 1) * IMAGE_CHUNK_DATA_SIZE]
            header = struct.pack("!8sIIB", img_id, idx, total_chunks, len(ext_bytes)) + ext_bytes
            nonce = os.urandom(12)
            ciphertext = aes.encrypt(nonce, header + slice_data, node.node_id)
            pkt = Packet(
                packet_type=PacketType.IMAGE_CHUNK,
                sender_id=node.node_id,
                payload=nonce + ciphertext,
            )
            packed_chunks.append(pkt.pack())

        ack_set: set[int] = set()
        ack_event = threading.Event()
        with state_lock:
            outgoing_acked[img_id] = ack_set
            outgoing_events[img_id] = ack_event

        base_idx = 0
        next_to_send = 0
        sent_times: dict[int, float] = {}
        retry_counts: dict[int, int] = {}

        try:
            while base_idx < total_chunks:
                if peer_id not in node.room.peers:
                    if not silent_on_missing_key:
                        on_error("對方已離開聊天室，圖片傳送中斷。")
                    return False

                now = time.monotonic()
                burst = 0
                while next_to_send < min(total_chunks, base_idx + IMAGE_WINDOW_SIZE):
                    node.net.send_unicast(packed_chunks[next_to_send], endpoint)
                    sent_times[next_to_send] = now
                    retry_counts[next_to_send] = 0
                    next_to_send += 1
                    burst += 1
                    if burst % 8 == 0:
                        time.sleep(0.001)

                ack_event.wait(timeout=0.02)
                ack_event.clear()

                with state_lock:
                    while base_idx in ack_set:
                        sent_times.pop(base_idx, None)
                        retry_counts.pop(base_idx, None)
                        base_idx += 1
                    unacked = [
                        i for i in range(base_idx, next_to_send) if i not in ack_set
                    ]

                now = time.monotonic()
                for idx in unacked:
                    if now - sent_times.get(idx, 0.0) >= IMAGE_ACK_TIMEOUT:
                        if retry_counts.get(idx, 0) >= IMAGE_MAX_RETRIES:
                            if not silent_on_missing_key:
                                on_error("圖片傳送逾時（網路掉包過多），請重試。")
                            return False
                        node.net.send_unicast(packed_chunks[idx], endpoint)
                        sent_times[idx] = now
                        retry_counts[idx] = retry_counts.get(idx, 0) + 1
            return True
        finally:
            with state_lock:
                outgoing_acked.pop(img_id, None)
                outgoing_events.pop(img_id, None)

    def _broadcast_avatar_via_image_channel(target_peer_id: bytes | None = None) -> None:
        """透過 IMAGE_CHUNK 滑動視窗通道傳送最大 10 MB 頭像原圖給對方。"""
        av_path_str = avatar_path_holder["path"]
        if not av_path_str:
            return
        av_path = Path(av_path_str)
        if not av_path.is_file():
            return
        file_size = av_path.stat().st_size
        if file_size == 0 or file_size > MAX_IMAGE_BYTES:
            return
        if _load_source_image(str(av_path)).isNull():
            return

        if target_peer_id is not None:
            session = node.room.peers.get(target_peer_id)
            if session is None or not node.identity.is_authenticated(target_peer_id):
                return
            targets = [(target_peer_id, session.endpoint)]
        else:
            targets = [
                (pid, session.endpoint)
                for pid, session in list(node.room.peers.items())
                if node.identity.is_authenticated(pid)
            ]

        if not targets:
            return

        raw_bytes = av_path.read_bytes()
        ext = _detect_image_ext(av_path)
        tag_ext = f"avatar:{ext}"
        img_id = os.urandom(8)

        def _avatar_worker() -> None:
            for pid, ep in targets:
                _send_binary_via_image_channel(
                    pid,
                    ep,
                    img_id,
                    tag_ext,
                    raw_bytes,
                    silent_on_missing_key=True,
                )

        threading.Thread(target=_avatar_worker, daemon=True).start()

    def send_profile_sync(request_reply: bool = False, push_avatar: bool = True) -> None:
        authed_exists = any(
            node.identity.is_authenticated(pid) for pid in node.room.peers
        )
        if not authed_exists:
            return
        has_avatar = bool(
            avatar_path_holder["path"] and Path(avatar_path_holder["path"]).is_file()
        )
        payload_json = json.dumps(
            {
                "name": node.name,
                "has_avatar": has_avatar,
                "img_key": base64.b64encode(local_img_key).decode("ascii"),
                "reply": request_reply,
            },
            ensure_ascii=False,
        )
        original_broadcast(f"{PROFILE_MSG_PREFIX}{payload_json}", False)
        if push_avatar and has_avatar:
            _broadcast_avatar_via_image_channel()

    def start_send_image(file_path_str: str) -> None:
        path = Path(file_path_str)
        if not path.is_file():
            on_error("找不到選擇的圖片檔案。")
            return

        file_size = path.stat().st_size
        if file_size == 0:
            on_error("圖片檔案為空，無法發送。")
            return
        if file_size > MAX_IMAGE_BYTES:
            mb = file_size / (1024 * 1024)
            on_error(f"圖片大小 {mb:.2f} MB 超過 10 MB 上限，已取消發送。")
            return

        img = _load_source_image(str(path))
        if img.isNull():
            on_error("無法解析此圖片格式，請選擇 PNG、JPG、WebP、GIF 或 BMP。")
            return

        authed_peers = [
            (pid, session.endpoint)
            for pid, session in list(node.room.peers.items())
            if node.identity.is_authenticated(pid)
        ]
        if not authed_peers:
            on_error("目前尚無已完成加密握手的節點，圖片未發送。")
            return

        raw_bytes = path.read_bytes()
        ext = _detect_image_ext(path)
        img_id = os.urandom(8)

        IMAGE_CACHE_DIR.mkdir(parents=True, exist_ok=True)
        local_copy = IMAGE_CACHE_DIR / f"self_{img_id.hex()}.{ext}"
        local_copy.write_bytes(raw_bytes)

        on_chat(
            ChatItem(
                msg_type="image",
                sender_id=node.node_id.hex(),
                sender_name=node.name,
                text="[圖片]",
                timestamp=_now_hhmm(),
                is_self=True,
                image_path=str(local_copy),
            )
        )

        def _worker() -> None:
            for pid, ep in authed_peers:
                _send_binary_via_image_channel(pid, ep, img_id, ext, raw_bytes)

        threading.Thread(target=_worker, daemon=True).start()

    def broadcast(text: str, corrupt_first_byte: bool = False) -> None:
        if len(text) > max_message_chars:
            msg = f"訊息超過 {max_message_chars} 字元上限（目前 {len(text)} 字），已取消發送。"
            node.ui.print_warning(msg)
            on_error(msg)
            return
        if len(text.encode("utf-8")) > max_message_bytes:
            msg = f"訊息編碼後超過 {max_message_bytes} Bytes 上限，已取消發送。"
            node.ui.print_warning(msg)
            on_error(msg)
            return
        authed_sessions = [
            session
            for pid, session in node.room.peers.items()
            if node.identity.is_authenticated(pid)
        ]
        if not authed_sessions:
            msg = "目前尚無已完成加密握手的節點，訊息未發送。"
            node.ui.print_system(msg)
            on_error(msg)
            return

        original_broadcast(text, corrupt_first_byte)
        if not text.startswith(PROFILE_MSG_PREFIX):
            on_chat(
                ChatItem(
                    msg_type="text",
                    sender_id=node.node_id.hex(),
                    sender_name=node.name,
                    text=text,
                    timestamp=_now_hhmm(),
                    is_self=True,
                )
            )

    node._broadcast_encrypted_message = broadcast

    node.ui = _WorkerUI(
        commands,
        node,
        avatar_path_holder,
        send_profile_sync,
        broadcast,
        start_send_image,
    )

    def target_authenticated() -> bool:
        if initial_target is None:
            return False
        for pid, session in node.room.peers.items():
            ep = session.endpoint
            if (
                ep.ip == initial_target.ip
                and ep.port == initial_target.port
                and ep.family == initial_target.family
                and node.identity.is_authenticated(pid)
            ):
                return True
        return False

    def send_discover(target: PeerEndpoint | None = None) -> None:
        info = json.dumps(
            {"name": node.name, "room": node.room_id}, ensure_ascii=False
        ).encode("utf-8")
        pkt = Packet(packet_type=PacketType.DISCOVER, sender_id=node.node_id, payload=info)
        raw = pkt.pack()
        if target is not None:
            node.net.send_unicast(raw, target)
            return

        node.net.broadcast_discover(raw)
        sent_endpoints: set[tuple[str, int]] = set()
        if initial_target is not None and not target_authenticated():
            node.net.send_unicast(raw, initial_target)
            sent_endpoints.add((initial_target.ip, initial_target.port))
        for session in list(node.room.peers.values()):
            ep = session.endpoint
            key = (ep.ip, ep.port)
            if key not in sent_endpoints:
                node.net.send_unicast(raw, ep)
                sent_endpoints.add(key)

    node._send_discover = send_discover

    original_handle_packet = node._handle_packet

    def handle_packet(raw: bytes, src: PeerEndpoint) -> None:
        try:
            pkt = Packet.unpack(raw)
        except Exception:  # noqa: BLE001
            original_handle_packet(raw, src)
            return

        if pkt.sender_id == node.node_id:
            return

        # 處理圖片 / 頭像 ACK 封包
        if pkt.packet_type == PacketType.IMAGE_ACK:
            if len(pkt.payload) >= 12:
                img_id, chunk_idx = struct.unpack("!8sI", pkt.payload[:12])
                with state_lock:
                    ack_set = outgoing_acked.get(img_id)
                    ev = outgoing_events.get(img_id)
                    if ack_set is not None:
                        ack_set.add(chunk_idx)
                    if ev is not None:
                        ev.set()
            return

        # 處理圖片 / 頭像資料分塊封包
        if pkt.packet_type == PacketType.IMAGE_CHUNK:
            if not node.identity.is_authenticated(pkt.sender_id) or len(pkt.payload) < 30:
                return
            nonce = pkt.payload[:12]
            ciphertext = pkt.payload[12:]
            try:
                plain = AESGCM(local_img_key).decrypt(nonce, ciphertext, pkt.sender_id)
                img_id, chunk_idx, total_chunks, ext_len = struct.unpack("!8sIIB", plain[:17])
                tag_ext = plain[17 : 17 + ext_len].decode("utf-8", errors="ignore") or "png"
                chunk_data = plain[17 + ext_len :]
            except Exception:  # noqa: BLE001
                return

            ack_pkt = Packet(
                packet_type=PacketType.IMAGE_ACK,
                sender_id=node.node_id,
                payload=struct.pack("!8sI", img_id, chunk_idx),
            )
            node.net.send_unicast(ack_pkt.pack(), src)

            if total_chunks == 0 or total_chunks > 12000 or chunk_idx >= total_chunks:
                return

            key_tuple = (pkt.sender_id, img_id)
            completed_bytes: bytes | None = None
            is_avatar = False
            clean_ext = "png"

            with state_lock:
                entry = incoming_images.get(key_tuple)
                if entry is None:
                    if tag_ext.startswith("avatar:"):
                        raw_ext = tag_ext.split(":", 1)[1]
                        avatar_flag = True
                    else:
                        raw_ext = tag_ext
                        avatar_flag = False
                    entry = {
                        "total": total_chunks,
                        "is_avatar": avatar_flag,
                        "ext": raw_ext if raw_ext in ("png", "jpg", "jpeg", "webp", "gif", "bmp") else "png",
                        "chunks": {},
                        "size": 0,
                        "ts": time.monotonic(),
                    }
                    incoming_images[key_tuple] = entry

                chunks_map: dict[int, bytes] = entry["chunks"]
                if chunk_idx not in chunks_map:
                    entry["size"] += len(chunk_data)
                    if entry["size"] > MAX_IMAGE_BYTES:
                        incoming_images.pop(key_tuple, None)
                        return
                    chunks_map[chunk_idx] = chunk_data
                    entry["ts"] = time.monotonic()

                if len(chunks_map) == entry["total"]:
                    completed_bytes = b"".join(chunks_map[i] for i in range(entry["total"]))
                    is_avatar = bool(entry["is_avatar"])
                    clean_ext = str(entry["ext"])
                    incoming_images.pop(key_tuple, None)

            if completed_bytes is not None:
                sender_hex = pkt.sender_id.hex()
                if is_avatar:
                    _clear_peer_avatar_cache(sender_hex)
                    AVATAR_CACHE_DIR.mkdir(parents=True, exist_ok=True)
                    avatar_file = AVATAR_CACHE_DIR / f"{sender_hex}.{clean_ext}"
                    avatar_file.write_bytes(completed_bytes)
                else:
                    IMAGE_CACHE_DIR.mkdir(parents=True, exist_ok=True)
                    saved_path = IMAGE_CACHE_DIR / f"{sender_hex}_{img_id.hex()}.{clean_ext}"
                    saved_path.write_bytes(completed_bytes)
                    on_chat(
                        ChatItem(
                            msg_type="image",
                            sender_id=sender_hex,
                            sender_name=node.room.get_peer_name(pkt.sender_id),
                            text="[圖片]",
                            timestamp=_now_hhmm(),
                            is_self=False,
                            image_path=str(saved_path),
                        )
                    )
            return

        original_handle_packet(raw, src)

        if pkt.packet_type not in (PacketType.DISCOVER, PacketType.DISCOVER_REPLY):
            return
        try:
            meta = json.loads(pkt.payload.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return
        if meta.get("room") != node.room_id:
            return
        peer_name = str(meta.get("name", "")).strip()
        if peer_name and pkt.sender_id in node.room.peers:
            node.room.peers[pkt.sender_id].name = peer_name

    node._handle_packet = handle_packet

    reassembler = node.reassembler
    original_add_chunk = reassembler.add_chunk

    def add_chunk(sender_id, msg_id, chunk_index, total_chunks, payload):
        full = original_add_chunk(
            sender_id=sender_id,
            msg_id=msg_id,
            chunk_index=chunk_index,
            total_chunks=total_chunks,
            payload=payload,
        )
        if full is not None:
            text = full.decode("utf-8", errors="replace")
            if text.startswith(PROFILE_MSG_PREFIX):
                try:
                    data = json.loads(text[len(PROFILE_MSG_PREFIX) :])
                    peer_name = str(data.get("name", "")).strip()
                    if peer_name and sender_id in node.room.peers:
                        node.room.peers[sender_id].name = peer_name
                    if not data.get("has_avatar", True):
                        _clear_peer_avatar_cache(sender_id.hex())
                    img_key_b64 = str(data.get("img_key") or "").strip()
                    if img_key_b64:
                        decoded_key = base64.b64decode(img_key_b64)
                        if len(decoded_key) == 32:
                            with state_lock:
                                peer_img_keys[sender_id] = decoded_key
                    if data.get("reply"):
                        send_profile_sync(request_reply=False, push_avatar=True)
                except Exception:  # noqa: BLE001
                    pass
                return full

            on_chat(
                ChatItem(
                    msg_type="text",
                    sender_id=sender_id.hex(),
                    sender_name=node.room.get_peer_name(sender_id),
                    text=text,
                    timestamp=_now_hhmm(),
                    is_self=False,
                )
            )
        return full

    reassembler.add_chunk = add_chunk

    identity = node.identity
    original_process_handshake = identity.process_handshake

    def process_handshake(peer_id, payload, local_sender_state):
        was_authenticated = identity.is_authenticated(peer_id)
        reply, peer_ratchet_state = original_process_handshake(
            peer_id=peer_id,
            payload=payload,
            local_sender_state=local_sender_state,
        )
        if peer_ratchet_state is not None and not was_authenticated:
            on_notice(f"{node.room.get_peer_name(peer_id)} 加入了聊天室")
            if reply is None:
                send_profile_sync(request_reply=True, push_avatar=True)
        return reply, peer_ratchet_state

    identity.process_handshake = process_handshake

    room = node.room
    original_handle_departure = room.handle_peer_departure

    def handle_peer_departure(peer_id):
        was_authenticated = identity.is_authenticated(peer_id)
        name = original_handle_departure(peer_id)
        with state_lock:
            peer_img_keys.pop(peer_id, None)
        if name is not None and was_authenticated:
            on_notice(f"{name} 離開了聊天室")
        return name

    room.handle_peer_departure = handle_peer_departure


class ChatWorker(QThread):
    """GUI 與網路引擎之間的橋接執行緒。"""

    session_started = Signal(str, str, int)
    message_received = Signal(ChatItem)
    system_notice = Signal(str)
    error_occurred = Signal(str)
    room_left = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._config: SessionConfig | None = None
        self._commands: "queue.Queue[tuple[str, object]]" = queue.Queue()
        self._node = None
        self._initial_avatar_path: str = ""

    def start_session(self, config: SessionConfig) -> None:
        if self.isRunning():
            self.error_occurred.emit("目前已有進行中的工作階段，請先離開聊天室。")
            return
        self._config = config
        self._initial_avatar_path = str(getattr(config, "avatar_path", "") or "").strip()
        self._commands = queue.Queue()
        self.start()

    def send_text_message(self, text: str) -> None:
        if not text.strip():
            return
        self._commands.put(("send", text))

    def send_image_message(self, file_path: str) -> None:
        if not file_path or not file_path.strip():
            return
        self._commands.put(("send_image", file_path.strip()))

    def connect_peer(self, endpoint_str: str) -> None:
        try:
            parse_endpoint(endpoint_str)
        except ValueError as exc:
            self.error_occurred.emit(f"位址格式無效: {exc}")
            return
        self._commands.put(("connect", endpoint_str))

    def update_nickname(self, new_name: str) -> None:
        self._commands.put(("nickname", new_name))

    def update_profile(self, new_name: str, avatar_path: str | None = None) -> None:
        self._commands.put(("profile", (new_name, str(avatar_path or "").strip())))

    def leave_room(self) -> None:
        if not self.isRunning():
            return
        self._commands.put(("leave", None))

    def run(self) -> None:
        config = self._config
        if config is None:
            self.error_occurred.emit("尚未設定工作階段參數。")
            return

        mode = (config.mode or "lan").lower()
        if mode not in ("lan", "ipv6"):
            self.error_occurred.emit(f"不支援的連線模式: {config.mode}")
            return

        try:
            port = int(config.port)
        except (TypeError, ValueError):
            self.error_occurred.emit(f"通訊埠格式無效: {config.port}")
            return
        if not (1 <= port <= 65535):
            self.error_occurred.emit(f"通訊埠需介於 1 到 65535: {config.port}")
            return

        initial_target: PeerEndpoint | None = None
        target_text = (config.initial_target_ip or "").strip()
        if mode == "ipv6" and target_text:
            try:
                initial_target = parse_endpoint(target_text)
            except ValueError as exc:
                self.error_occurred.emit(f"目標位址格式無效: {exc}")
                return

        name = (config.nickname or "").strip() or socket.gethostname()

        try:
            node_cls = _load_p2p_node_class()
            module = sys.modules.get(node_cls.__module__)
            max_chars = getattr(module, "MAX_MESSAGE_CHARS", 4000)
            max_bytes = getattr(module, "MAX_MESSAGE_BYTES", 12000)
            node = node_cls(name=name, room_id=config.room_id, port=port)
        except OSError as exc:
            self.error_occurred.emit(f"無法綁定 UDP 埠 {port}（可能已被其他程式占用）: {exc}")
            return
        except Exception as exc:  # noqa: BLE001
            self.error_occurred.emit(f"啟動工作階段失敗: {exc}")
            return

        _wire_node(
            node,
            on_chat=self.message_received.emit,
            on_notice=self.system_notice.emit,
            on_error=self.error_occurred.emit,
            commands=self._commands,
            initial_target=initial_target,
            initial_avatar_path=self._initial_avatar_path,
            max_message_chars=max_chars,
            max_message_bytes=max_bytes,
        )

        self._node = node
        self.session_started.emit(node.node_id.hex(), node.room_id, node.net.bind_port)

        try:
            node.run()
        except Exception as exc:  # noqa: BLE001
            self.error_occurred.emit(f"網路引擎異常終止: {exc}")
        finally:
            self._node = None
            self.room_left.emit()