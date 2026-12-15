import argparse
import json
from pathlib import Path
import socket
import sys

from PySide6.QtWidgets import QApplication

from core.chat_worker import ChatWorker
from core.models import ChatItem, SessionConfig
from ui.chat_view import ChatView
from ui.settings_dialog import SettingsDialog
from ui.theme import apply_theme, current_theme, normalize_theme


class GuiBridge:
    """整合 core.chat_worker.ChatWorker 與 ChatView / Theme / 本地設定的橋接層。"""

    def __init__(
        self,
        name: str,
        room_id: str,
        port: int,
        mode: str = "lan",
        initial_target_ip: str = "",
        worker: ChatWorker | None = None,
        view: ChatView | None = None,
    ) -> None:
        self._app = QApplication.instance() or QApplication(sys.argv)
        self._port = int(port)
        self._room_id = room_id
        self._mode = mode
        self._initial_target_ip = initial_target_ip

        self._settings_path = Path(f"user_settings_{self._port}.json")
        saved = self._load_user_settings()
        self._nickname: str = saved.get("display_name") or name or socket.gethostname()
        self._avatar_path: str = saved.get("avatar_path", "")
        self._theme: str = normalize_theme(saved.get("theme"))
        apply_theme(self._theme)

        self.worker = worker or ChatWorker()
        self.view = view or ChatView()

        self._connect_signals()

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

    def _connect_signals(self) -> None:
        # ChatWorker -> 畫面
        self.worker.session_started.connect(self._on_session_started)
        self.worker.message_received.connect(self._on_message_received)
        self.worker.system_notice.connect(self.view.append_system_notice)
        self.worker.error_occurred.connect(self.view.show_error)
        self.worker.room_left.connect(self._on_room_left)

        # 畫面 -> ChatWorker / 設定 / 主題
        self.view.send_message_requested.connect(self.worker.send_text_message)
        self.view.connect_peer_requested.connect(self.worker.connect_peer)
        self.view.leave_room_requested.connect(self.worker.leave_room)
        self.view.open_settings_requested.connect(self._on_open_settings)
        self.view.theme_toggle_requested.connect(self._on_toggle_theme)

    def _on_session_started(self, node_id_hex: str, room_id: str, port: int) -> None:
        self._room_id = room_id
        self._port = port
        short_id = node_id_hex[:8]
        self.view.setWindowTitle(f"P2P 加密聊天室 - {self._nickname} ({room_id})")
        self.view.set_room_context(
            room_id=room_id,
            port=port,
            local_name=self._nickname,
            local_avatar_path=self._avatar_path or None,
            ipv6_available=True,
        )
        self.view.append_system_notice(
            f"已連線房間：{room_id}（節點 ID：{short_id}，埠號：{port}）"
        )

    def _on_message_received(self, item: ChatItem) -> None:
        if item.msg_type == "system":
            self.view.append_system_notice(item.text)
            return

        if item.is_self:
            avatar = self._avatar_path or None
        else:
            avatar = self._resolve_peer_avatar(item.sender_name)

        try:
            self.view.append_message(item, avatar_path=avatar)
        except TypeError:
            self.view.append_message(item)

    def _on_toggle_theme(self) -> None:
        next_theme = "dark" if current_theme() == "light" else "light"
        self._theme = apply_theme(next_theme)
        self._save_user_settings(self._nickname, self._avatar_path, self._theme)

    def _on_open_settings(self) -> None:
        try:
            dialog = SettingsDialog(
                current_name=self._nickname,
                current_avatar=self._avatar_path,
                current_theme=self._theme,
                parent=self.view,
            )
        except TypeError:
            dialog = SettingsDialog(
                current_name=self._nickname,
                current_avatar=self._avatar_path,
                parent=self.view,
            )

        if not dialog.exec():
            return

        new_name, new_avatar = dialog.get_settings()
        final_name = new_name or self._nickname
        name_changed = final_name != self._nickname

        self._nickname = final_name
        self._avatar_path = new_avatar
        self._save_user_settings(final_name, new_avatar, self._theme)

        if name_changed:
            self.worker.update_nickname(final_name)

        avatar_arg = self._avatar_path or None
        self.view.setWindowTitle(f"P2P 加密聊天室 - {final_name} ({self._room_id})")
        self.view.set_room_context(
            room_id=self._room_id,
            port=self._port,
            local_name=final_name,
            local_avatar_path=avatar_arg,
            ipv6_available=True,
        )
        if hasattr(self.view, "update_local_profile"):
            self.view.update_local_profile(final_name, avatar_arg)
        self.view.append_system_notice(f"已更新個人設定：暱稱「{final_name}」")

    def _on_room_left(self) -> None:
        # 若同學的啟動頁有接管切換邏輯，可在此替換成切回啟動頁；目前直接關閉聊天視窗
        self.view.close()

    def start(self) -> int:
        config = SessionConfig(
            mode=self._mode,
            room_id=self._room_id,
            port=self._port,
            nickname=self._nickname,
            initial_target_ip=self._initial_target_ip,
        )
        self.view.resize(800, 620)
        self.view.show()
        self.worker.start_session(config)

        def _shutdown() -> None:
            if self.worker.isRunning():
                self.worker.leave_room()
                self.worker.wait(2000)

        self._app.aboutToQuit.connect(_shutdown)
        return self._app.exec()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="P2P Secure Chat GUI Bridge")
    parser.add_argument("--port", type=int, default=50001, help="本地綁定 UDP 通訊埠")
    parser.add_argument("--name", type=str, default=socket.gethostname(), help="顯示暱稱")
    parser.add_argument("--room", type=str, default="nuk-cs-room", help="房間識別碼")
    parser.add_argument("--mode", type=str, default="lan", choices=["lan", "ipv6"], help="連線模式")
    parser.add_argument("--target", type=str, default="", help="IPv6/直連初始目標位址")
    args = parser.parse_args()

    bridge = GuiBridge(
        name=args.name,
        room_id=args.room,
        port=args.port,
        mode=args.mode,
        initial_target_ip=args.target,
    )
    raise SystemExit(bridge.start())