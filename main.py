import argparse
import json
import queue
import socket
import threading
import time

from network.dual_socket import DualStackUDP, PeerEndpoint, parse_endpoint
from protocol.packet import Packet, PacketParseError, PacketType
from security.identity import HandshakeError, NodeIdentity
from security.ratchet import CipherIntegrityError, GroupCipherEngine, RatchetError
from transport.chunker import ReassemblyBuffer, chunk_bytes
from transport.reliable_udp import ReliableTransport

ENCRYPTED_CHUNK_LIMIT = 1060  # 預留 8B 棘輪索引 + 16B GCM Tag，總長不超過 1100B


class Milestone3Node:
    def __init__(self, name: str, room_id: str, port: int) -> None:
        self.name = name
        self.room_id = room_id
        self.identity = NodeIdentity(room_id=room_id)
        self.node_id = self.identity.node_id

        self.net = DualStackUDP(bind_port=port)
        self.transport = ReliableTransport(local_node_id=self.node_id, net=self.net)
        self.cipher = GroupCipherEngine()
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

    def _initiate_handshake_if_needed(self, peer_id: bytes, ep: PeerEndpoint) -> None:
        if self.identity.is_authenticated(peer_id) or self.identity.has_pending(peer_id):
            return
        # 由 Node_ID 較小的一方主動發起 HS_STEP_1，避免對稱重複發起
        if self.node_id < peer_id:
            step1_payload = self.identity.create_step1(peer_id)
            self.transport.send_reliable(
                target_id=peer_id,
                endpoint=ep,
                packet_type=PacketType.HANDSHAKE,
                payload=step1_payload,
            )

    def _broadcast_encrypted_message(self, text: str, corrupt_first_byte: bool = False) -> None:
        authed_peers = [
            (pid, info)
            for pid, info in self.peers.items()
            if self.identity.is_authenticated(pid)
        ]
        if not authed_peers:
            print("[提示] 目前尚無已完成加密握手的節點，訊息未發送。")
            return

        raw_text = text.encode("utf-8")
        chunks = chunk_bytes(raw_text, max_chunk_size=ENCRYPTED_CHUNK_LIMIT)
        total_chunks = len(chunks)
        msg_id = self._next_msg_id()

        for peer_id, (_, ep) in authed_peers:
            for idx, chunk_data in enumerate(chunks):
                seq = self.transport._next_seq(peer_id)
                pkt = Packet(
                    packet_type=PacketType.DATA_MSG,
                    sender_id=self.node_id,
                    seq_num=seq,
                    msg_id=msg_id,
                    chunk_index=idx,
                    total_chunks=total_chunks,
                )
                self.cipher.encrypt_packet(pkt, chunk_data)

                if corrupt_first_byte and idx == 0:
                    tampered = bytearray(pkt.payload)
                    tampered[-1] ^= 0xFF  # 翻轉最後 1 Byte 破壞 GCM 驗證標籤
                    pkt.payload = bytes(tampered)

                raw = pkt.pack()
                self.transport._raw_send(raw, ep)
                from transport.reliable_udp import _InFlightPacket
                self.transport._in_flight[(peer_id, seq)] = _InFlightPacket(
                    target_id=peer_id,
                    endpoint=ep,
                    packet=pkt,
                    raw_bytes=raw,
                    sent_at=time.monotonic(),
                    rto=self.transport.initial_rto,
                )

    def _handle_packet(self, raw: bytes, src: PeerEndpoint) -> None:
        try:
            pkt = Packet.unpack(raw)
        except PacketParseError as exc:
            print(f"[警告] 收到異常封包來自 {src.display()}: {exc}")
            return

        if pkt.sender_id == self.node_id:
            return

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
                print(f"\n[系統] 探索到節點: {peer_name} ({pkt.sender_id.hex()[:8]}) @ {src.display()}")

            if pkt.packet_type == PacketType.DISCOVER:
                reply_info = json.dumps({"name": self.name, "room": self.room_id}).encode("utf-8")
                reply_pkt = Packet(
                    packet_type=PacketType.DISCOVER_REPLY,
                    sender_id=self.node_id,
                    payload=reply_info,
                )
                self.net.send_unicast(reply_pkt.pack(), src)

            self._initiate_handshake_if_needed(pkt.sender_id, src)

        elif pkt.packet_type == PacketType.HANDSHAKE:
            try:
                reply_payload, peer_ratchet_state = self.identity.process_handshake(
                    peer_id=pkt.sender_id,
                    payload=pkt.payload,
                    local_sender_state=self.cipher.sender_ratchet.export_state(),
                )
                if peer_ratchet_state is not None:
                    p_epoch, p_idx, p_ck = peer_ratchet_state
                    self.cipher.register_peer_ratchet(pkt.sender_id, p_epoch, p_idx, p_ck)
                    peer_name = self.peers.get(pkt.sender_id, (pkt.sender_id.hex()[:8], src))[0]
                    print(f"[安全] 已完成雙向認證與 X25519 金鑰交換: {peer_name} (Epoch={p_epoch})")

                if reply_payload is not None:
                    self.transport.send_reliable(
                        target_id=pkt.sender_id,
                        endpoint=src,
                        packet_type=PacketType.HANDSHAKE,
                        payload=reply_payload,
                    )
            except HandshakeError as exc:
                print(f"[安全警告] 握手驗證拒絕來自 {src.display()}: {exc}")

        elif pkt.packet_type == PacketType.DATA_MSG:
            try:
                plain_chunk = self.cipher.decrypt_packet(pkt)
            except (CipherIntegrityError, RatchetError) as exc:
                print(f"[安全警告] 攔截異常加密封包來自 {src.display()}: {exc}")
                return

            full_payload = self.reassembler.add_chunk(
                sender_id=pkt.sender_id,
                msg_id=pkt.msg_id,
                chunk_index=pkt.chunk_index,
                total_chunks=pkt.total_chunks,
                payload=plain_chunk,
            )
            if full_payload is not None:
                peer_name = self.peers.get(pkt.sender_id, (pkt.sender_id.hex()[:8], src))[0]
                text = full_payload.decode("utf-8", errors="replace")
                chunk_tag = f" | {pkt.total_chunks} chunks" if pkt.total_chunks > 1 else ""
                print(f"[E2EE | {peer_name}{chunk_tag}] {text}")

        elif pkt.packet_type == PacketType.LEAVE:
            if pkt.sender_id in self.peers:
                peer_name, _ = self.peers.pop(pkt.sender_id)
                self.transport.remove_peer(pkt.sender_id)
                self.identity.remove_peer(pkt.sender_id)
                self.cipher.remove_peer(pkt.sender_id)
                print(f"\n[系統] 節點離線並清除金鑰狀態: {peer_name}")

    def _handle_command(self, line: str) -> None:
        line = line.strip()
        if not line:
            return

        if line == "/quit":
            for peer_id, (_, ep) in list(self.peers.items()):
                self.transport.send_reliable(peer_id, ep, PacketType.LEAVE)
            time.sleep(0.1)
            self.running = False

        elif line == "/secinfo":
            sr = self.cipher.sender_ratchet
            print(f"--- 密碼學狀態 | 本機 Node_ID: {self.node_id.hex()[:8]} | 發送 Epoch={sr.epoch}, Chain_Idx={sr.chain_index} ---")
            for nid, (pname, ep) in self.peers.items():
                authed = "已認證 (AES-256-GCM)" if self.identity.is_authenticated(nid) else "握手中"
                rr = self.cipher.peer_ratchets.get(nid)
                r_info = f"接收 Next_Idx={rr.next_index}, Skipped={len(rr.skipped_keys)}" if rr else "無"
                print(f"  * {pname} ({nid.hex()[:8]}) @ {ep.display()} -> {authed} | {r_info}")

        elif line.startswith("/connect "):
            target_str = line.split(" ", 1)[1]
            try:
                ep = parse_endpoint(target_str)
                self._send_discover(target=ep)
            except ValueError as exc:
                print(f"[錯誤] 位址格式無效: {exc}")

        elif line == "/tampertest":
            print("[測試] 發送一筆密文遭竄改的封包，驗證接收端 GCM 驗證機制...")
            self._broadcast_encrypted_message("Tampered payload test", corrupt_first_byte=True)

        elif line == "/longtest":
            sample = "【端對端加密與棘輪分塊測試】" + ("E2EE_Ratchet_Chunk_Verification_" * 140) + "【加密結尾】"
            self._broadcast_encrypted_message(sample)

        else:
            self._broadcast_encrypted_message(line)

    def run(self) -> None:
        print("=== P2P Secure Chat (里程碑 3：X25519 + Ed25519 + AES-256-GCM 單向棘輪) ===")
        print(f"節點名稱: {self.name} | 密碼學 Node_ID: {self.node_id.hex()[:8]} | 監聽埠: {self.net.bind_port}")
        print("指令: /connect [IPv6]:Port | /secinfo 檢視金鑰棘輪 | /longtest | /tampertest 竄改測試 | /quit\n")

        threading.Thread(target=self._stdin_worker, daemon=True).start()
        last_discover = 0.0
        last_cleanup = 0.0

        try:
            while self.running:
                now = time.monotonic()
                if now - last_discover >= 3.0:
                    self._send_discover()
                    for pid, (_, ep) in self.peers.items():
                        self._initiate_handshake_if_needed(pid, ep)
                    last_discover = now

                if now - last_cleanup >= 5.0:
                    self.reassembler.cleanup_expired()
                    self.cipher.cleanup_all_skipped()
                    last_cleanup = now

                dead_peers = self.transport.poll_retransmissions()
                for dead_id in dead_peers:
                    if dead_id in self.peers:
                        peer_name, _ = self.peers.pop(dead_id)
                        self.transport.remove_peer(dead_id)
                        self.identity.remove_peer(dead_id)
                        self.cipher.remove_peer(dead_id)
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
    parser = argparse.ArgumentParser(description="P2P Secure Chat Milestone 3")
    parser.add_argument("--port", type=int, default=50000, help="本地綁定 UDP 通訊埠")
    parser.add_argument("--name", type=str, default=socket.gethostname(), help="顯示暱稱")
    parser.add_argument("--room", type=str, default="nuk-cs-room", help="房間識別碼")
    args = parser.parse_args()

    node = Milestone3Node(name=args.name, room_id=args.room, port=args.port)
    node.run()