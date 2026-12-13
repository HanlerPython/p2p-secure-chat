import argparse
import json
import socket
import time

from network.dual_socket import DualStackUDP, PeerEndpoint, parse_endpoint
from protocol.packet import Packet, PacketParseError, PacketType
from security.identity import HandshakeError, NodeIdentity
from security.ratchet import CipherIntegrityError, GroupCipherEngine, RatchetError
from session.room_manager import RoomManager
from transport.chunker import ReassemblyBuffer, chunk_bytes
from transport.reliable_udp import ReliableTransport
from ui.cli import TerminalUI

ENCRYPTED_CHUNK_LIMIT = 1060  # 預留 8B 棘輪索引 + 16B GCM Tag，總長不超過 1100B
MAX_MESSAGE_CHARS = 4000      # 單次發送最大字元數
MAX_MESSAGE_BYTES = 12000     # 單次發送最大 UTF-8 位元組數（最多 12 個分塊）


class P2PChatNode:
    def __init__(self, name: str, room_id: str, port: int) -> None:
        self.name = name
        self.room_id = room_id
        self.identity = NodeIdentity(room_id=room_id)
        self.node_id = self.identity.node_id

        self.net = DualStackUDP(bind_port=port)
        self.transport = ReliableTransport(local_node_id=self.node_id, net=self.net)
        self.cipher = GroupCipherEngine()
        self.reassembler = ReassemblyBuffer(expire_seconds=15.0)
        self.room = RoomManager(
            local_node_id=self.node_id,
            identity=self.identity,
            cipher=self.cipher,
            transport=self.transport,
            heartbeat_interval=3.0,
            peer_timeout=10.0,
        )
        self.ui = TerminalUI()
        self.msg_id_counter = 0
        self._pex_last_attempt: dict[bytes, float] = {}
        self.running = True

    def _next_msg_id(self) -> int:
        self.msg_id_counter = (self.msg_id_counter + 1) & 0xFFFFFFFF
        if self.msg_id_counter == 0:
            self.msg_id_counter = 1
        return self.msg_id_counter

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
        if self.node_id < peer_id:
            step1_payload = self.identity.create_step1(peer_id)
            self.transport.send_reliable(
                target_id=peer_id,
                endpoint=ep,
                packet_type=PacketType.HANDSHAKE,
                payload=step1_payload,
            )

    def _broadcast_encrypted_message(self, text: str, corrupt_first_byte: bool = False) -> None:
        if len(text) > MAX_MESSAGE_CHARS:
            self.ui.print_warning(f"訊息超過 {MAX_MESSAGE_CHARS} 字元上限（目前 {len(text)} 字），已取消發送。")
            return

        raw_text = text.encode("utf-8")
        if len(raw_text) > MAX_MESSAGE_BYTES:
            self.ui.print_warning(f"訊息編碼後超過 {MAX_MESSAGE_BYTES} Bytes 上限，已取消發送。")
            return
        authed_sessions = [
            session
            for pid, session in self.room.peers.items()
            if self.identity.is_authenticated(pid)
        ]
        if not authed_sessions:
            self.ui.print_system("目前尚無已完成加密握手的節點，訊息未發送。")
            return

        raw_text = text.encode("utf-8")
        chunks = chunk_bytes(raw_text, max_chunk_size=ENCRYPTED_CHUNK_LIMIT)
        total_chunks = len(chunks)
        msg_id = self._next_msg_id()

        for idx, chunk_data in enumerate(chunks):
            base_pkt = Packet(
                packet_type=PacketType.DATA_MSG,
                sender_id=self.node_id,
                msg_id=msg_id,
                chunk_index=idx,
                total_chunks=total_chunks,
            )
            self.cipher.encrypt_packet(base_pkt, chunk_data)

            if corrupt_first_byte and idx == 0:
                tampered = bytearray(base_pkt.payload)
                tampered[-1] ^= 0xFF
                base_pkt.payload = bytes(tampered)

            for session in authed_sessions:
                peer_pkt = Packet(
                    packet_type=PacketType.DATA_MSG,
                    sender_id=self.node_id,
                    seq_num=self.transport.allocate_seq(session.node_id),
                    msg_id=msg_id,
                    chunk_index=idx,
                    total_chunks=total_chunks,
                    nonce=base_pkt.nonce,
                    payload=base_pkt.payload,
                )
                self.transport.send_prepared_packet(session.node_id, session.endpoint, peer_pkt)

    def _handle_packet(self, raw: bytes, src: PeerEndpoint) -> None:
        try:
            pkt = Packet.unpack(raw)
        except PacketParseError as exc:
            self.ui.print_warning(f"收到異常封包來自 {src.display()}: {exc}")
            return

        if pkt.sender_id == self.node_id:
            return

        if not self.transport.process_incoming(pkt, src):
            return

        self.room.touch_peer(pkt.sender_id)

        if pkt.packet_type in (PacketType.DISCOVER, PacketType.DISCOVER_REPLY):
            try:
                meta = json.loads(pkt.payload.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                return

            if meta.get("room") != self.room_id:
                return

            peer_name = str(meta.get("name", "Unknown"))
            is_new = self.room.register_or_update_peer(pkt.sender_id, peer_name, src)
            if is_new:
                self.ui.print_system(f"探索到節點: {peer_name} ({pkt.sender_id.hex()[:8]}) @ {src.display()}")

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
                    peer_name = self.room.get_peer_name(pkt.sender_id)
                    self.ui.print_security(
                        f"已完成雙向認證與 X25519 金鑰交換: {peer_name} (Epoch={p_epoch})"
                    )
                    self.room.send_peer_exchange(self.room_id)

                if reply_payload is not None:
                    self.transport.send_reliable(
                        target_id=pkt.sender_id,
                        endpoint=src,
                        packet_type=PacketType.HANDSHAKE,
                        payload=reply_payload,
                    )
            except HandshakeError as exc:
                self.ui.print_warning(f"握手驗證拒絕來自 {src.display()}: {exc}")

        elif pkt.packet_type == PacketType.PEER_EXCHANGE:
            if not self.identity.is_authenticated(pkt.sender_id):
                return
            try:
                data = json.loads(pkt.payload.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                return

            if data.get("room") != self.room_id or not isinstance(data.get("peers"), list):
                return

            now = time.monotonic()
            for item in data["peers"]:
                try:
                    cand_id = bytes.fromhex(str(item["id"]))
                    cand_name = str(item.get("name", "Unknown"))
                    cand_ep = parse_endpoint(str(item["endpoint"]))
                except (KeyError, ValueError):
                    continue

                if len(cand_id) != 16 or cand_id == self.node_id:
                    continue
                if cand_id in self.room.peers:
                    continue
                if (now - self._pex_last_attempt.get(cand_id, 0.0)) < 5.0:
                    continue

                self._pex_last_attempt[cand_id] = now
                self.ui.print_system(
                    f"透過節點交換發現成員 {cand_name} ({cand_id.hex()[:8]}) @ {cand_ep.display()}，發起自動直連..."
                )
                self._send_discover(target=cand_ep)

        elif pkt.packet_type == PacketType.KEY_ROTATE:
            if not self.identity.is_authenticated(pkt.sender_id):
                return
            try:
                new_epoch, new_idx, new_ck = self.identity.decrypt_sender_key_from_peer(
                    peer_id=pkt.sender_id,
                    enc_nonce=pkt.nonce,
                    ciphertext=pkt.payload,
                )
                self.cipher.register_peer_ratchet(pkt.sender_id, new_epoch, new_idx, new_ck)
                peer_name = self.room.get_peer_name(pkt.sender_id)
                self.ui.print_security(
                    f"已接收 {peer_name} 的群組輪換新金鑰 (更新至 Epoch={new_epoch})"
                )
            except (HandshakeError, RatchetError) as exc:
                self.ui.print_warning(f"金鑰輪換封包驗證失敗來自 {src.display()}: {exc}")

        elif pkt.packet_type == PacketType.DATA_MSG:
            try:
                plain_chunk = self.cipher.decrypt_packet(pkt)
            except (CipherIntegrityError, RatchetError) as exc:
                self.ui.print_warning(f"攔截異常加密封包來自 {src.display()}: {exc}")
                return

            full_payload = self.reassembler.add_chunk(
                sender_id=pkt.sender_id,
                msg_id=pkt.msg_id,
                chunk_index=pkt.chunk_index,
                total_chunks=pkt.total_chunks,
                payload=plain_chunk,
            )
            if full_payload is not None:
                peer_name = self.room.get_peer_name(pkt.sender_id)
                text = full_payload.decode("utf-8", errors="replace")
                self.ui.print_chat(peer_name, text, pkt.total_chunks)

        elif pkt.packet_type == PacketType.LEAVE:
            departed_name = self.room.handle_peer_departure(pkt.sender_id)
            if departed_name is not None:
                new_epoch = self.cipher.sender_ratchet.epoch
                self.ui.print_security(
                    f"成員 {departed_name} 已主動離開，本機發送金鑰已強制輪換至 Epoch={new_epoch}"
                )

        elif pkt.packet_type == PacketType.HEARTBEAT:
            pass

    def _handle_command(self, line: str) -> None:
        line = line.strip()
        if not line:
            return

        if line == "/quit":
            for peer_id, session in list(self.room.peers.items()):
                self.transport.send_reliable(peer_id, session.endpoint, PacketType.LEAVE)
            time.sleep(0.15)
            self.running = False

        elif line == "/peers":
            print(
                f"--- 線上節點 ({len(self.room.peers)}) | 待確認 ACK: {self.transport.pending_ack_count} ---"
            )
            for nid, session in self.room.peers.items():
                idle = time.monotonic() - session.last_seen
                print(
                    f"  * {session.name} ({nid.hex()[:8]}) -> {session.endpoint.display()} (閒置 {idle:.1f}s)"
                )

        elif line == "/secinfo":
            sr = self.cipher.sender_ratchet
            print(
                f"--- 密碼學狀態 | 本機 ID: {self.node_id.hex()[:8]} | 本機發送 Epoch={sr.epoch}, Chain_Idx={sr.chain_index} ---"
            )
            for nid, session in self.room.peers.items():
                authed = "已認證 (AES-256-GCM)" if self.identity.is_authenticated(nid) else "握手中"
                rr = self.cipher.peer_ratchets.get(nid)
                r_info = (
                    f"接收 Epoch={rr.epoch}, Next_Idx={rr.next_index}, Skipped={len(rr.skipped_keys)}"
                    if rr
                    else "無"
                )
                print(f"  * {session.name} ({nid.hex()[:8]}) -> {authed} | {r_info}")

        elif line.startswith("/connect "):
            target_str = line.split(" ", 1)[1]
            try:
                ep = parse_endpoint(target_str)
                self.ui.print_system(f"正在向 {ep.display()} 發起跨網段直連探索...")
                self._send_discover(target=ep)
            except ValueError as exc:
                self.ui.print_warning(f"位址格式無效: {exc}")

        elif line.startswith("/drop "):
            try:
                rate = float(line.split(" ", 1)[1])
                if not (0.0 <= rate <= 0.9):
                    raise ValueError
                self.transport.simulated_drop_rate = rate
                self.ui.print_system(f"模擬網路掉包率已設定為 {rate * 100:.0f}%")
            except ValueError:
                self.ui.print_warning("請輸入 0.0 至 0.9 之間的數值（例如: /drop 0.25）")

        elif line == "/tampertest":
            self.ui.print_system("發送一筆密文遭竄改的封包，驗證接收端 GCM 驗證機制...")
            self._broadcast_encrypted_message("Tampered payload test", corrupt_first_byte=True)

        elif line == "/longtest":
            sample = (
                "【全系統端對端加密與分塊整合測試】"
                + ("FullMesh_ReliableUDP_E2EE_Verification_" * 120)
                + "【測試完成】"
            )
            self._broadcast_encrypted_message(sample)

        else:
            self._broadcast_encrypted_message(line)

    def run(self) -> None:
        self.ui.print_banner(self.name, self.node_id.hex()[:8], self.room_id, self.net.bind_port)
        self.ui.start()

        last_discover = 0.0
        last_heartbeat = 0.0
        last_cleanup = 0.0

        try:
            while self.running:
                now = time.monotonic()

                if now - last_discover >= 3.0:
                    self._send_discover()
                    for pid, session in list(self.room.peers.items()):
                        self._initiate_handshake_if_needed(pid, session.endpoint)
                    last_discover = now

                if now - last_heartbeat >= self.room.heartbeat_interval:
                    self.room.send_heartbeats()
                    last_heartbeat = now

                if now - last_cleanup >= 2.0:
                    self.reassembler.cleanup_expired()
                    self.cipher.cleanup_all_skipped()

                    # 檢查心跳逾時節點並觸發金鑰強制輪換
                    for _, departed_name in self.room.sweep_timed_out_peers():
                        new_epoch = self.cipher.sender_ratchet.epoch
                        self.ui.print_security(
                            f"成員 {departed_name} 心跳超時離線，本機發送金鑰已強制輪換至 Epoch={new_epoch}"
                        )
                    last_cleanup = now

                # 檢查可靠傳輸重傳超時節點並觸發金鑰強制輪換
                for dead_id in self.transport.poll_retransmissions():
                    departed_name = self.room.handle_peer_departure(dead_id)
                    if departed_name is not None:
                        new_epoch = self.cipher.sender_ratchet.epoch
                        self.ui.print_security(
                            f"成員 {departed_name} 傳輸超時離線，本機發送金鑰已強制輪換至 Epoch={new_epoch}"
                        )

                for raw_data, src_ep in self.net.poll_receive(timeout=0.05):
                    self._handle_packet(raw_data, src_ep)

                for cmd in self.ui.poll_commands():
                    self._handle_command(cmd)
        except KeyboardInterrupt:
            pass
        finally:
            self.ui.stop()
            self.net.close()
            self.ui.print_system("Socket 已關閉，程式結束。")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="P2P Secure Chat")
    parser.add_argument("--port", type=int, default=50000, help="本地綁定 UDP 通訊埠")
    parser.add_argument("--name", type=str, default=socket.gethostname(), help="顯示暱稱")
    parser.add_argument("--room", type=str, default="nuk-cs-room", help="房間識別碼")
    args = parser.parse_args()

    node = P2PChatNode(name=args.name, room_id=args.room, port=args.port)
    node.run()