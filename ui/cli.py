import queue
import threading


class TerminalUI:
    """非阻塞終端機輸入佇列與結構化訊息輸出介面"""

    def __init__(self) -> None:
        self._input_queue: queue.Queue[str] = queue.Queue()
        self._running = True

    def start(self) -> None:
        threading.Thread(target=self._stdin_worker, daemon=True).start()

    def stop(self) -> None:
        self._running = False

    def _stdin_worker(self) -> None:
        while self._running:
            try:
                line = input()
                self._input_queue.put(line)
            except EOFError:
                self._running = False
                break

    def poll_commands(self) -> list[str]:
        commands: list[str] = []
        while not self._input_queue.empty():
            commands.append(self._input_queue.get_nowait())
        return commands

    @staticmethod
    def print_banner(name: str, node_id_hex: str, room_id: str, port: int) -> None:
        print("=== P2P Secure Chat (Zero-Server Reliable UDP + E2EE) ===")
        print(f"節點名稱: {name} | Node_ID: {node_id_hex} | 房間: {room_id} | 監聽埠: {port}")
        print(
            "指令: /connect [IPv6]:Port | /peers | /secinfo | /drop <0~0.9> | /longtest | /tampertest | /quit\n"
        )

    @staticmethod
    def print_system(msg: str) -> None:
        print(f"[系統] {msg}")

    @staticmethod
    def print_security(msg: str) -> None:
        print(f"[安全] {msg}")

    @staticmethod
    def print_warning(msg: str) -> None:
        print(f"[警告] {msg}")

    @staticmethod
    def print_chat(sender_name: str, text: str, total_chunks: int = 1) -> None:
        chunk_tag = f" | {total_chunks} chunks" if total_chunks > 1 else ""
        print(f"[E2EE | {sender_name}{chunk_tag}] {text}")