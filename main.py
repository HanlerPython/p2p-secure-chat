import argparse
import json
import os
import queue
import socket
import threading
import time

from network.dual_socket import DualStackUDP, PeerEndpoint, parse_endpoint
from protocol.packet import Packet, PacketParseError, PacketType
from transport.chunker import ReassemblyBuffer, chunk_bytes
from transport.reliable_udp import ReliableTransport


class Milestone2Node:
    def __init__(self, name: str, room_id: str, port: int) -> None:
        self.name = name
        self.room_id = room_id
        self.node_id = os.urandom(16)
        self.net = DualStackUDP(bind_port=port)
        self.transport = ReliableTransport(local_node_id=self.node_id, net=self.net)
        self.reassembler = ReassemblyBuffer(expire_seconds=15.0)

        self.peers: dict[bytes, tuple[str, PeerEndpoint]] = {}
        self.msg_id_counter = 0
        self.input_queue: queue.Queue[str] = queue.Queue()
        self.running = True

    def _next_msg_id(self) -> int:
        self.msg_id_counter = (self.msg_id_counter + 1) & 0xFFFFFFFF
        if self.msg_id_counter == 0:
            self.msg_id_counter = 1
        return self.msg_id_counter

    def _stdin_worker(self) -> None:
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

    def _broadcast_chat_message(self, text: str) -> None:
        if not self.peers:
            print("[提示] 目前尚無其他連線節點，訊息未發送。")
            return

        raw_text = text.encode("utf-8")
        chunks = chunk_bytes(raw_text)
        total_chunks = len(chunks)
        msg_id = self._next_msg_id()

        if total_chunks > 1:
            print(f"[傳輸] 長訊息 ({len(raw_text)} Bytes) 已切割為 {total_chunks} 個分塊 (Msg_ID={msg_id}) 發送")

        for peer_id, (_, ep) in self.peers.items():
            for idx, chunk_data in enumerate(chunks):
                self.transport.send_reliable(
                    target_id=peer_id,
                    endpoint=ep,
                    packet_type=PacketType.DATA_MSG,
                    payload=chunk_data,
                    msg_id=msg_id,
                    chunk_index=idx,
                    total_chunks=total_chunks,
                )

    def _handle_packet(self, raw: bytes, src: PeerEndpoint) -> None:
        try:
            pkt = Packet.unpack(raw)
        except PacketParseError as exc:
            print(f"[警告] 收到異常封包來自 {src.display()}: {exc}")
            return

        if pkt.sender_id == self.node_id:
            return

        # 交由可靠傳輸層處理 ACK 核銷與重複封包過濾
        if not self.transport.process_incoming(pkt, src):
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
            full_payload = self.reassembler.add_chunk(
                sender_id=pkt.sender_id,
                msg_id=pkt.msg_id,
                chunk_index=pkt.chunk_index,
                total_chunks=pkt.total_chunks,
                payload=pkt.payload,
            )
            if full_payload is not None:
                peer_name = self.peers.get(pkt.sender_id, (pkt.sender_id.hex()[:8], src))[0]
                text = full_payload.decode("utf-8", errors="replace")
                chunk_tag = f" | {pkt.total_chunks} chunks" if pkt.total_chunks > 1 else ""
                print(f"[{peer_name}{chunk_tag}] {text}")

        elif pkt.packet_type == PacketType.LEAVE:
            if pkt.sender_id in self.peers:
                peer_name, _ = self.peers.pop(pkt.sender_id)
                self.transport.remove_peer(pkt.sender_id)
                print(f"\n[系統] 節點離線: {peer_name}")

    def _handle_command(self, line: str) -> None:
        line = line.strip()
        if not line:
            return

        if line == "/quit":
            for peer_id, (_, ep) in list(self.peers.items()):
                self.transport.send_reliable(peer_id, ep, PacketType.LEAVE)
            time.sleep(0.1)
            self.running = False

        elif line == "/peers":
            print(f"--- 線上節點 ({len(self.peers)}) | 待確認 ACK 封包數: {self.transport.pending_ack_count} ---")
            for nid, (pname, ep) in self.peers.items():
                print(f"  * {pname} ({nid.hex()[:8]}) -> {ep.display()}")

        elif line.startswith("/connect "):
            target_str = line.split(" ", 1)[1]
            try:
                ep = parse_endpoint(target_str)
                print(f"[系統] 正在向 {ep.display()} 發起跨網段直連探索...")
                self._send_discover(target=ep)
            except ValueError as exc:
                print(f"[錯誤] 位址格式無效: {exc}")

        elif line.startswith("/drop "):
            try:
                rate = float(line.split(" ", 1)[1])
                if not (0.0 <= rate <= 0.9):
                    raise ValueError
                self.transport.simulated_drop_rate = rate
                print(f"[測試] 模擬網路掉包率已設定為 {rate * 100:.0f}%")
            except ValueError:
                print("[錯誤] 請輸入 0.0 至 0.9 之間的數值（例如: /drop 0.25）")

        elif line == "/longtest":
            sample = "【可靠傳輸與分塊壓力測試】" + ("ReliableUDP_Chunking_Verification_" * 140) + "【結尾標記】"
            self._broadcast_chat_message(sample)

        else:
            self._broadcast_chat_message(line)

    def run(self) -> None:
        print("=== P2P Secure Chat (里程碑 2：Reliable UDP + 應用層分塊) ===")
        print(f"節點名稱: {self.name} | Node_ID: {self.node_id.hex()[:8]} | 房間: {self.room_id} | 監聽埠: {self.net.bind_port}")
        print("指令: /connect [IPv6]:Port | /drop <0~0.9> 模擬掉包 | /longtest 長訊息分塊測試 | /peers | /quit\n")

        threading.Thread(target=self._stdin_worker, daemon=True).start()
        last_discover = 0.0
        last_cleanup = 0.0

        try:
            while self.running:
                now = time.monotonic()
                if now - last_discover >= 3.0:
                    self._send_discover()
                    last_discover = now

                if now - last_cleanup >= 5.0:
                    self.reassembler.cleanup_expired()
                    last_cleanup = now

                # 檢查超時未收到 ACK 的封包並觸發重傳
                dead_peers = self.transport.poll_retransmissions()
                for dead_id in dead_peers:
                    if dead_id in self.peers:
                        peer_name, _ = self.peers.pop(dead_id)
                        self.transport.remove_peer(dead_id)
                        print(f"\n[系統] 節點重傳超時判定離線: {peer_name}")

                for raw_data, src_ep in self.net.poll_receive(timeout=0.05):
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
    parser = argparse.ArgumentParser(description="P2P Secure Chat Milestone 2")
    parser.add_argument("--port", type=int, default=50000, help="本地綁定 UDP 通訊埠")
    parser.add_argument("--name", type=str, default=socket.gethostname(), help="顯示暱稱")
    parser.add_argument("--room", type=str, default="nuk-cs-room", help="房間識別碼")
    args = parser.parse_args()

    node = Milestone2Node(name=args.name, room_id=args.room, port=args.port)
    node.run()