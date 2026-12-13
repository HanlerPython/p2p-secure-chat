from dataclasses import dataclass, field
import random
import time
from network.dual_socket import DualStackUDP, PeerEndpoint
from protocol.packet import Packet, PacketType


@dataclass(slots=True)
class ReceiveWindow:
    """接收端滑動視窗：過濾重複封包並支援亂序抵達"""

    window_size: int = 256
    base_seq: int = 0
    seen: set[int] = field(default_factory=set)

    def evaluate(self, seq: int) -> tuple[bool, bool]:
        """
        評估收到的封包序號，回傳 (是否應回覆 ACK, 是否為首次收到的新封包)。
        """
        if seq <= 0:
            return False, False

        # 已確認過或視窗內已收過的重複封包：仍須重送 ACK（防上次 ACK 遺失），但不重複交付上層
        if seq <= self.base_seq or seq in self.seen:
            return True, False

        # 超出接收視窗上限，暫時丟棄
        if seq > self.base_seq + self.window_size:
            return False, False

        self.seen.add(seq)
        while (self.base_seq + 1) in self.seen:
            self.seen.remove(self.base_seq + 1)
            self.base_seq += 1

        return True, True


@dataclass(slots=True)
class _InFlightPacket:
    target_id: bytes
    endpoint: PeerEndpoint
    packet: Packet
    raw_bytes: bytes
    sent_at: float
    rto: float
    retries: int = 0


class ReliableTransport:
    """基於 UDP 的點對點可靠傳輸引擎"""

    def __init__(
        self,
        local_node_id: bytes,
        net: DualStackUDP,
        initial_rto: float = 0.3,
        max_retries: int = 5,
    ) -> None:
        self.local_node_id = local_node_id
        self.net = net
        self.initial_rto = initial_rto
        self.max_retries = max_retries
        self.simulated_drop_rate: float = 0.0  # 測試用模擬掉包率 (0.0 ~ 1.0)

        self._tx_seq: dict[bytes, int] = {}
        self._rx_windows: dict[bytes, ReceiveWindow] = {}
        self._in_flight: dict[tuple[bytes, int], _InFlightPacket] = {}

    def _next_seq(self, target_id: bytes) -> int:
        seq = self._tx_seq.get(target_id, 0) + 1
        self._tx_seq[target_id] = seq
        return seq

    def _raw_send(self, raw: bytes, endpoint: PeerEndpoint) -> None:
        if self.simulated_drop_rate > 0.0 and random.random() < self.simulated_drop_rate:
            return
        self.net.send_unicast(raw, endpoint)

    def allocate_seq(self, target_id: bytes) -> int:
        """預先配發點對點序號，供上層組裝標頭並計算 AEAD AAD"""
        return self._next_seq(target_id)

    def send_prepared_packet(self, target_id: bytes, endpoint: PeerEndpoint, pkt: Packet) -> None:
        """發送已填妥序號與加密酬載的封包，並納入超時重傳佇列"""
        raw = pkt.pack()
        self._raw_send(raw, endpoint)
        self._in_flight[(target_id, pkt.seq_num)] = _InFlightPacket(
            target_id=target_id,
            endpoint=endpoint,
            packet=pkt,
            raw_bytes=raw,
            sent_at=time.monotonic(),
            rto=self.initial_rto,
        )

    def send_reliable(
        self,
        target_id: bytes,
        endpoint: PeerEndpoint,
        packet_type: PacketType,
        payload: bytes = b"",
        msg_id: int = 0,
        chunk_index: int = 0,
        total_chunks: int = 1,
    ) -> int:
        """配發點對點序號、立即發送並納入超時重傳佇列，回傳配發的 Sequence Number"""
        seq = self._next_seq(target_id)
        pkt = Packet(
            packet_type=packet_type,
            sender_id=self.local_node_id,
            seq_num=seq,
            msg_id=msg_id,
            chunk_index=chunk_index,
            total_chunks=total_chunks,
            payload=payload,
        )
        raw = pkt.pack()
        self._raw_send(raw, endpoint)

        self._in_flight[(target_id, seq)] = _InFlightPacket(
            target_id=target_id,
            endpoint=endpoint,
            packet=pkt,
            raw_bytes=raw,
            sent_at=time.monotonic(),
            rto=self.initial_rto,
        )
        return seq

    def process_incoming(self, pkt: Packet, src_ep: PeerEndpoint) -> bool:
        """
        處理可靠傳輸層邏輯（ACK 核銷、滑動視窗去重與自動回傳 ACK）。
        回傳 True 代表此封包為首次抵達的有效封包，可交由上層處理。
        """
        if pkt.packet_type == PacketType.ACK:
            self._in_flight.pop((pkt.sender_id, pkt.seq_num), None)
            return False

        if pkt.packet_type in (
            PacketType.HANDSHAKE,
            PacketType.DATA_MSG,
            PacketType.LEAVE,
            PacketType.KEY_ROTATE,
            PacketType.PEER_EXCHANGE
            ):
            win = self._rx_windows.setdefault(pkt.sender_id, ReceiveWindow())
            should_ack, is_new = win.evaluate(pkt.seq_num)
            if should_ack:
                ack_pkt = Packet(
                    packet_type=PacketType.ACK,
                    sender_id=self.local_node_id,
                    seq_num=pkt.seq_num,
                    msg_id=pkt.msg_id,
                    chunk_index=pkt.chunk_index,
                    total_chunks=pkt.total_chunks,
                )
                self._raw_send(ack_pkt.pack(), src_ep)
            return is_new

        return True

    def poll_retransmissions(self) -> list[bytes]:
        """檢查超時未收到 ACK 的封包並執行重傳，回傳超過重試上限的無回應節點 ID 清單"""
        now = time.monotonic()
        dead_peers: list[bytes] = []
        expired_keys: list[tuple[bytes, int]] = []

        for key, item in self._in_flight.items():
            if (now - item.sent_at) >= item.rto:
                if item.retries >= self.max_retries:
                    expired_keys.append(key)
                    if item.target_id not in dead_peers:
                        dead_peers.append(item.target_id)
                else:
                    item.retries += 1
                    item.sent_at = now
                    item.rto = min(item.rto * 2.0, 3.0)  # 指數退避上限 3 秒
                    self._raw_send(item.raw_bytes, item.endpoint)

        for key in expired_keys:
            del self._in_flight[key]

        return dead_peers

    def remove_peer(self, peer_id: bytes) -> None:
        """清除離線節點的序號與重傳佇列狀態"""
        self._tx_seq.pop(peer_id, None)
        self._rx_windows.pop(peer_id, None)
        keys_to_del = [k for k in self._in_flight if k[0] == peer_id]
        for k in keys_to_del:
            del self._in_flight[k]

    @property
    def pending_ack_count(self) -> int:
        return len(self._in_flight)