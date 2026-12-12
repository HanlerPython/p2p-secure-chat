import argparse
import json
import os
import queue
import socket
import threading
import time

from network.dual_socket import DualStackUDP, PeerEndpoint, parse_endpoint
from protocol.packet import Packet, PacketParseError, PacketType


class Milestone1Node:
    def __init__(self, name: str, room_id: str, port: int) -> None:
        self.name = name
        self.room_id = room_id
        self.node_id = os.urandom(16)
        self.net = DualStackUDP(bind_port=port)
        self.peers: dict[bytes, tuple[str, PeerEndpoint]] = {}  # node_id -> (name, endpoint)
        self.seq_counter = 0
        self.input_queue: queue.Queue[str] = queue.Queue()
        self.running = True

    def _stdin_worker(self) -> None:
        """獨立執行緒讀取終端機輸入，避免 Windows 下 selectors 無法監聽 stdin"""
        while self.running:
            try:
                line = input()
                self.input_queue.put(line)
            except EOFError:
                self.running = False
                break

    def _send_discover(self, target: PeerEndpoint | None = None) -> None:
        info = json.dumps({"name": self.name, "room": self.room_id}).encode("utf-8")
        pkt = Packet(packet_type=PacketType.DISCOVER, sender_id=self.node_id, payload=info)
        raw = pkt.pack()
        if target:
            self.net.send_unicast(raw, target)
        else:
            self.net.broadcast_discover(raw)

    def _handle_packet(self, raw: bytes, src: PeerEndpoint) -> None:
        try:
            pkt = Packet.unpack(raw)
        except PacketParseError as exc:
            print(f"[警告] 收到異常封包來自 {src.display()}: {exc}")
            return

        # 忽略自己發出的廣播/多播封包
        if pkt.sender_id == self.node_id:
            return

        if pkt.packet_type in (PacketType.DISCOVER, PacketType.DISCOVER_REPLY):
            try:
                meta = json.loads(pkt.payload.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                return

            if meta.get("room") != self.room_id:
                return

            peer_name = str(meta.get("name", "Unknown"))
            is_new = pkt.sender_id not in self.peers
            self.peers[pkt.sender_id] = (peer_name, src)

            if is_new:
                print(f"\n[系統] 節點上線: {peer_name} ({pkt.sender_id.hex()[:8]}) @ {src.display()}")

            if pkt.packet_type == PacketType.DISCOVER:
                reply_info = json.dumps({"name": self.name, "room": self.room_id}).encode("utf-8")
                reply_pkt = Packet(
                    packet_type=PacketType.DISCOVER_REPLY,
                    sender_id=self.node_id,
                    payload=reply_info,
                )
                self.net.send_unicast(reply_pkt.pack(), src)

        elif pkt.packet_type == PacketType.DATA_MSG:
            peer_name = self.peers.get(pkt.sender_id, (pkt.sender_id.hex()[:8], src))[0]
            text = pkt.payload.decode("utf-8", errors="replace")
            print(f"[{peer_name} | Seq={pkt.seq_num}] {text}")

        elif pkt.packet_type == PacketType.LEAVE:
            if pkt.sender_id in self.peers:
                peer_name, _ = self.peers.pop(pkt.sender_id)
                print(f"\n[系統] 節點離線: {peer_name}")

    def _handle_command(self, line: str) -> None:
        line = line.strip()
        if not line:
            return

        if line == "/quit":
            leave_pkt = Packet(packet_type=PacketType.LEAVE, sender_id=self.node_id)
            raw = leave_pkt.pack()
            for _, ep in self.peers.values():
                self.net.send_unicast(raw, ep)
            self.running = False

        elif line == "/peers":
            print(f"--- 線上節點 ({len(self.peers)}) ---")
            for nid, (pname, ep) in self.peers.items():
                print(f"  * {pname} ({nid.hex()[:8]}) -> {ep.display()}")

        elif line.startswith("/connect "):
            target_str = line.split(" ", 1)[1]
            try:
                ep = parse_endpoint(target_str)
                print(f"[系統] 正在向 {ep.display()} 發起跨網段直連探索...")
                self._send_discover(target=ep)
            except ValueError as exc:
                print(f"[錯誤] 位址格式無效 (範例: [2001:db8::1]:50000 或 127.0.0.1:50002): {exc}")

        else:
            if not self.peers:
                print("[提示] 目前尚無其他連線節點，訊息未發送。")
                return
            self.seq_counter += 1
            msg_pkt = Packet(
                packet_type=PacketType.DATA_MSG,
                sender_id=self.node_id,
                seq_num=self.seq_counter,
                payload=line.encode("utf-8"),
            )
            raw = msg_pkt.pack()
            for _, ep in self.peers.values():
                self.net.send_unicast(raw, ep)

    def run(self) -> None:
        print(f"=== P2P Secure Chat (里程碑 1 原型) ===")
        print(f"節點名稱: {self.name} | Node_ID: {self.node_id.hex()[:8]} | 房間: {self.room_id} | 監聽埠: {self.net.bind_port}")
        print("指令說明: 直接輸入文字群聊 | /connect [IPv6]:Port 手動連線 | /peers 查看成員 | /quit 離開\n")

        threading.Thread(target=self._stdin_worker, daemon=True).start()
        last_discover = 0.0

        try:
            while self.running:
                now = time.monotonic()
                if now - last_discover >= 3.0:
                    self._send_discover()
                    last_discover = now

                for raw_data, src_ep in self.net.poll_receive(timeout=0.1):
                    self._handle_packet(raw_data, src_ep)

                while not self.input_queue.empty():
                    cmd = self.input_queue.get_nowait()
                    self._handle_command(cmd)
        except KeyboardInterrupt:
            pass
        finally:
            self.net.close()
            print("[系統] Socket 已關閉，程式結束。")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="P2P Secure Chat Milestone 1")
    parser.add_argument("--port", type=int, default=50000, help="本地綁定 UDP 通訊埠")
    parser.add_argument("--name", type=str, default=socket.gethostname(), help="顯示暱稱")
    parser.add_argument("--room", type=str, default="nuk-cs-room", help="房間識別碼")
    args = parser.parse_args()

    node = Milestone1Node(name=args.name, room_id=args.room, port=args.port)
    node.run()