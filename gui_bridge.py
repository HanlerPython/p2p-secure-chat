import argparse
from datetime import datetime
import json
from pathlib import Path
import socket
import threading
import time

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication

from main import MAX_MESSAGE_BYTES, MAX_MESSAGE_CHARS, P2PChatNode
from network.dual_socket import parse_endpoint
from protocol.packet import PacketType
from ui.chat_view import ChatView
from ui.settings_dialog import SettingsDialog
from ui.theme import apply_theme, current_theme, normalize_theme
from ui.widgets.message_bubble import ChatItem


class _UiDispatcher(QObject):
    """將背景網路執行緒的事件安全轉派至 Qt 主執行緒。"""

    system_notice = Signal(str)
    warning_notice = Signal(str)
    chat_received = Signal(str, str, int)  # sender_name, text, total_chunks
    peer_connected_ui = Signal(str, str)  # peer_id_hex, peer_name


class GuiBridge:
    def __init__(self, name: str, room_id: str, port: int) -> None:
        self._app = QApplication.instance() or QApplication([])
        self._settings_path = Path(f"user_settings_{port}.json")
        saved = self._load_user_settings()
        resolved_name = saved.get("display_name") or name
        self._avatar_path: str = saved.get("avatar_path", "")
        self._theme: str = normalize_theme(saved.get("theme"))
        apply_theme(self._theme)

        self.node = P2PChatNode(name=resolved_name, room_id=room_id, port=port)
        self.view = ChatView()
        self.dispatcher = _UiDispatcher()
        self._node_thread: threading.Thread | None = None

        self._patch_node_ui_hooks()
        self._connect_signals()

    def _resolve_peer_avatar(self, sender_name: str) -> str | None:
        for path in Path(".").glob("user_settings_*.json"):
            if path.resolve() == self._settings_path.resolve():
                continue
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if not isinstance(data, dict):
                continue
            peer_name = str(data.get("display_name", "")).strip()
            peer_avatar = str(data.get("avatar_path", "")).strip()
            if peer_name == sender_name and peer_avatar and Path(peer_avatar).exists():
                return peer_avatar
        return None

    def _load_user_settings(self) -> dict[str, str]:
        if not self._settings_path.exists():
            return {}
        try:
            data = json.loads(self._settings_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return {
                    "display_name": str(data.get("display_name", "")).strip(),
                    "avatar_path": str(data.get("avatar_path", "")).strip(),
                    "theme": normalize_theme(data.get("theme")),
                }
        except (OSError, json.JSONDecodeError):
            pass
        return {}

    def _save_user_settings(
        self,
        display_name: str,
        avatar_path: str,
        theme: str | None = None,
    ) -> None:
        payload = {
            "display_name": display_name,
            "avatar_path": avatar_path,
            "theme": normalize_theme(theme if theme is not None else self._theme),
        }
        self._settings_path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    def _patch_node_ui_hooks(self) -> None:
        """讓 P2PChatNode 的輸出事件轉向 Qt 信號，不直接操作 GUI 元件。"""
        d = self.dispatcher

        def _print_banner(name: str, node_id_hex: str, room_id: str, port: int) -> None:
            d.system_notice.emit(
                f"節點啟動：{name} (ID: {node_id_hex})｜房間：{room_id}｜埠號：{port}"
            )

        def _print_system(msg: str) -> None:
            d.system_notice.emit(msg)

        def _print_security(msg: str) -> None:
            d.system_notice.emit(f"[安全] {msg}")

        def _print_warning(msg: str) -> None:
            d.warning_notice.emit(msg)

        def _print_chat(sender_name: str, text: str, total_chunks: int = 1) -> None:
            d.chat_received.emit(sender_name, text, total_chunks)

        # 覆寫實例方法，保留原本 TerminalUI 類別不動
        self.node.ui.start = lambda: None
        self.node.ui.stop = lambda: None
        self.node.ui.poll_commands = lambda: []
        self.node.ui.print_banner = _print_banner
        self.node.ui.print_system = _print_system
        self.node.ui.print_security = _print_security
        self.node.ui.print_warning = _print_warning
        self.node.ui.print_chat = _print_chat

    def _connect_signals(self) -> None:
        # 網路 -> 畫面
        self.dispatcher.system_notice.connect(self.view.append_system_notice)
        self.dispatcher.warning_notice.connect(self._on_warning)
        self.dispatcher.chat_received.connect(self._on_chat_received)

        # 畫面 -> 網路 / 設定 / 主題
        self.view.send_message_requested.connect(self._on_send_message)
        self.view.connect_peer_requested.connect(self._on_connect_peer)
        self.view.leave_room_requested.connect(self._on_leave_room)
        self.view.open_settings_requested.connect(self._on_open_settings)
        self.view.theme_toggle_requested.connect(self._on_toggle_theme)

    def _on_toggle_theme(self) -> None:
        next_theme = "dark" if current_theme() == "light" else "light"
        self._theme = apply_theme(next_theme)
        self._save_user_settings(self.node.name, self._avatar_path, self._theme)

    def _on_open_settings(self) -> None:
        try:
            dialog = SettingsDialog(
                current_name=self.node.name,
                current_avatar=self._avatar_path,
                current_theme=self._theme,
                parent=self.view,
            )
        except TypeError:
            dialog = SettingsDialog(
                current_name=self.node.name,
                current_avatar=self._avatar_path,
                parent=self.view,
            )
        if not dialog.exec():
            return

        new_name, new_avatar = dialog.get_settings()
        final_name = new_name or self.node.name
        self.node.name = final_name
        self._avatar_path = new_avatar
        self._save_user_settings(final_name, new_avatar, self._theme)

        ipv6_ok = getattr(self.node.net, "ipv6_enabled", True)
        avatar_arg = self._avatar_path or None
        self.view.setWindowTitle(f"P2P 加密聊天室 - {final_name} ({self.node.room_id})")
        self.view.set_room_context(
            room_id=self.node.room_id,
            port=self.node.net.bind_port,
            local_name=final_name,
            local_avatar_path=avatar_arg,
            ipv6_available=bool(ipv6_ok),
        )
        if hasattr(self.view, "update_local_profile"):
            self.view.update_local_profile(final_name, avatar_arg)
        self.view.append_system_notice(f"已更新個人設定：暱稱「{final_name}」")

    def _on_warning(self, msg: str) -> None:
        self.view.append_system_notice(f"[警告] {msg}")

    def _on_chat_received(self, sender_name: str, text: str, total_chunks: int) -> None:
        display_text = f"{text}\n（{total_chunks} 個分塊已重組）" if total_chunks > 1 else text
        now_str = datetime.now().strftime("%H:%M")
        peer_avatar = self._resolve_peer_avatar(sender_name)
        item = ChatItem(
            msg_type="text",
            sender_id=sender_name,
            sender_name=sender_name,
            text=display_text,
            timestamp=now_str,
            is_self=False,
        )
        try:
            self.view.append_message(item, avatar_path=peer_avatar)
        except TypeError:
            self.view.append_message(item)

    def _on_send_message(self, text: str) -> None:
        if len(text) > MAX_MESSAGE_CHARS:
            self.view.show_error(f"訊息超過 {MAX_MESSAGE_CHARS} 字元上限。")
            return
        if len(text.encode("utf-8")) > MAX_MESSAGE_BYTES:
            self.view.show_error(f"訊息超過 {MAX_MESSAGE_BYTES} Bytes 上限。")
            return

        authed_sessions = [
            session
            for pid, session in self.node.room.peers.items()
            if self.node.identity.is_authenticated(pid)
        ]
        if not authed_sessions:
            self.view.append_system_notice("目前尚無已完成加密握手的節點，訊息未送出。")
            return

        self.node._broadcast_encrypted_message(text)
        now_str = datetime.now().strftime("%H:%M")
        self.view.append_message(
            ChatItem(
                msg_type="text",
                sender_id=self.node.node_id.hex()[:8],
                sender_name=self.node.name,
                text=text,
                timestamp=now_str,
                is_self=True,
            )
        )

    def _on_connect_peer(self, endpoint_str: str) -> None:
        try:
            ep = parse_endpoint(endpoint_str)
            self.node._send_discover(target=ep)
        except ValueError as exc:
            self.view.show_error(f"位址格式無效：{exc}")

    def _on_leave_room(self) -> None:
        for peer_id, session in list(self.node.room.peers.items()):
            self.node.transport.send_reliable(peer_id, session.endpoint, PacketType.LEAVE)
        time.sleep(0.1)
        self.node.running = False
        self.view.close()

    def start(self) -> int:
        ipv6_ok = getattr(self.node.net, "ipv6_enabled", True)

        self.view.setWindowTitle(f"P2P 加密聊天室 - {self.node.name} ({self.node.room_id})")
        self.view.resize(800, 620)
        self.view.set_room_context(
            room_id=self.node.room_id,
            port=self.node.net.bind_port,
            local_name=self.node.name,
            local_avatar_path=self._avatar_path or None,
            ipv6_available=bool(ipv6_ok),
        )

        self._node_thread = threading.Thread(target=self.node.run, daemon=True)
        self._node_thread.start()

        self.view.show()
        try:
            return self._app.exec()
        finally:
            self.node.running = False
            if self._node_thread and self._node_thread.is_alive():
                self._node_thread.join(timeout=1.5)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="P2P Secure Chat GUI Bridge")
    parser.add_argument("--port", type=int, default=50001, help="本地綁定 UDP 通訊埠")
    parser.add_argument("--name", type=str, default=socket.gethostname(), help="顯示暱稱")
    parser.add_argument("--room", type=str, default="nuk-cs-room", help="房間識別碼")
    args = parser.parse_args()

    bridge = GuiBridge(name=args.name, room_id=args.room, port=args.port)
    raise SystemExit(bridge.start())