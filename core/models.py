"""跨執行緒傳遞給 GUI 的核心資料結構定義。"""

from dataclasses import dataclass, field
from datetime import datetime


def _now_hhmm() -> str:
    return datetime.now().strftime("%H:%M")


@dataclass(slots=True)
class SessionConfig:
    """啟動設定頁產生的連線參數。"""

    mode: str = "lan"              # "lan" 或 "ipv6"
    room_id: str = "nuk-cs-room"
    port: int = 50000
    nickname: str = ""             # 留空時由背景引擎自動填入 socket.gethostname()
    initial_target_ip: str = ""    # 僅 "ipv6" 模式使用，格式如 "[2001:db8::1]:50000" 或 "192.168.1.5:50000"
    avatar_path: str = ""          # 本機頭像路徑（選填）


@dataclass(slots=True)
class ChatItem:
    """單一聊天項目（文字訊息、圖片訊息或系統通知）。"""

    msg_type: str = "text"         # "text"、"image" 或 "system"
    sender_id: str = ""
    sender_name: str = ""
    text: str = ""
    timestamp: str = field(default_factory=_now_hhmm)
    is_self: bool = False
    image_path: str = ""           # msg_type == "image" 時的本地圖片路徑