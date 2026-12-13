from dataclasses import dataclass
import ipaddress
import json
import time
from network.dual_socket import PeerEndpoint
from protocol.packet import Packet, PacketType
from security.identity import NodeIdentity
from security.ratchet import GroupCipherEngine
from transport.reliable_udp import ReliableTransport


@dataclass(slots=True)
class PeerSession:
    node_id: bytes
    name: str
    endpoint: PeerEndpoint
    last_seen: float


class RoomManager:
    """Full Mesh 群組成員狀態機、心跳保活與成員離開金鑰輪換"""

    def __init__(
        self,
        local_node_id: bytes,
        identity: NodeIdentity,
        cipher: GroupCipherEngine,
        transport: ReliableTransport,
        heartbeat_interval: float = 3.0,
        peer_timeout: float = 10.0,
    ) -> None:
        self.local_node_id = local_node_id
        self.identity = identity
        self.cipher = cipher
        self.transport = transport
        self.heartbeat_interval = heartbeat_interval
        self.peer_timeout = peer_timeout

        self.peers: dict[bytes, PeerSession] = {}

    def register_or_update_peer(self, node_id: bytes, name: str, endpoint: PeerEndpoint) -> bool:
        """新增或更新在線節點資訊與最後活躍時間，回傳是否為新加入節點"""
        now = time.monotonic()
        existing = self.peers.get(node_id)
        if existing is None:
            self.peers[node_id] = PeerSession(
                node_id=node_id,
                name=name,
                endpoint=endpoint,
                last_seen=now,
            )
            return True

        existing.name = name
        existing.endpoint = endpoint
        existing.last_seen = now
        return False

    def touch_peer(self, node_id: bytes) -> None:
        """收到該節點的任何合法封包時刷新活躍時間戳"""
        session = self.peers.get(node_id)
        if session is not None:
            session.last_seen = time.monotonic()

    def get_peer_name(self, node_id: bytes) -> str:
        session = self.peers.get(node_id)
        return session.name if session is not None else node_id.hex()[:8]

    def send_heartbeats(self) -> None:
        """向所有已認證節點發送單播保活心跳（維持跨網段 IPv6 防火牆狀態放行）"""
        for peer_id, session in self.peers.items():
            if not self.identity.is_authenticated(peer_id):
                continue
            hb_pkt = Packet(
                packet_type=PacketType.HEARTBEAT,
                sender_id=self.local_node_id,
            )
            self.transport.net.send_unicast(hb_pkt.pack(), session.endpoint)

    def sweep_timed_out_peers(self) -> list[tuple[bytes, str]]:
        """檢查超過 peer_timeout 未回應的節點並觸發金鑰輪換，回傳離線節點清單"""
        now = time.monotonic()
        expired_ids = [
            pid
            for pid, session in self.peers.items()
            if (now - session.last_seen) > self.peer_timeout
        ]
        removed: list[tuple[bytes, str]] = []
        for pid in expired_ids:
            name = self.handle_peer_departure(pid)
            if name is not None:
                removed.append((pid, name))
        return removed

    def handle_peer_departure(self, departed_id: bytes) -> str | None:
        """
        移除離線節點並強制執行群組發送鏈金鑰輪換（Post-Compromise Security）。
        回傳離線節點名稱；若該節點已不在清單中則回傳 None。
        """
        session = self.peers.pop(departed_id, None)
        if session is None:
            return None

        was_authenticated = self.identity.is_authenticated(departed_id)
        self.transport.remove_peer(departed_id)
        self.identity.remove_peer(departed_id)
        self.cipher.remove_peer(departed_id)

        # 若離線者曾持有群組發送鏈金鑰，必須立即輪換至新 Epoch 並透過成對金鑰重發給剩餘成員
        if was_authenticated:
            self._rotate_and_distribute_sender_key()

        return session.name

    def _rotate_and_distribute_sender_key(self) -> None:
        new_epoch, new_idx, new_ck = self.cipher.sender_ratchet.rotate_epoch()
        authed_remaining = [
            session
            for pid, session in self.peers.items()
            if self.identity.is_authenticated(pid)
        ]
        if not authed_remaining:
            return

        for session in authed_remaining:
            enc_nonce, ciphertext = self.identity.encrypt_sender_key_for_peer(
                peer_id=session.node_id,
                epoch=new_epoch,
                chain_index=new_idx,
                chain_key=new_ck,
            )
            seq = self.transport.allocate_seq(session.node_id)
            rotate_pkt = Packet(
                packet_type=PacketType.KEY_ROTATE,
                sender_id=self.local_node_id,
                seq_num=seq,
                nonce=enc_nonce,
                payload=ciphertext,
            )
            self.transport.send_prepared_packet(session.node_id, session.endpoint, rotate_pkt)

    def build_peer_exchange_payload(self, target_peer_id: bytes, room_id: str) -> bytes | None:
        """打包除目標節點外的其餘已認證成員端點清單，無可分享節點時回傳 None"""
        peer_list: list[dict[str, str]] = []
        for pid, session in self.peers.items():
            if pid == target_peer_id or not self.identity.is_authenticated(pid):
                continue
            try:
                ip_obj = ipaddress.ip_address(session.endpoint.ip)
                if ip_obj.is_link_local:
                    continue
            except ValueError:
                continue

            peer_list.append(
                {
                    "id": pid.hex(),
                    "name": session.name,
                    "endpoint": session.endpoint.display(),
                }
            )

        if not peer_list:
            return None

        data = {"room": room_id, "peers": peer_list}
        return json.dumps(data).encode("utf-8")

    def send_peer_exchange(self, room_id: str, target_peer_id: bytes | None = None) -> None:
        """透過可靠傳輸向指定新成員或全體已認證成員發送已知節點清單"""
        targets = (
            [self.peers[target_peer_id]]
            if target_peer_id is not None and target_peer_id in self.peers
            else list(self.peers.values())
        )
        for session in targets:
            if not self.identity.is_authenticated(session.node_id):
                continue
            payload = self.build_peer_exchange_payload(session.node_id, room_id)
            if payload is not None:
                self.transport.send_reliable(
                    target_id=session.node_id,
                    endpoint=session.endpoint,
                    packet_type=PacketType.PEER_EXCHANGE,
                    payload=payload,
                )