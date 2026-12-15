from dataclasses import dataclass
from enum import IntEnum
import struct

PROTOCOL_VERSION = 1
HEADER_FORMAT = "!BB16sIIHHH12s"
HEADER_SIZE = struct.calcsize(HEADER_FORMAT)  # 44 Bytes
MAX_PAYLOAD_SIZE = 1100  # 預留標頭與密碼學標籤空間，防止觸發 IP 分片


class PacketType(IntEnum):
    DISCOVER = 0x01        # 同區網節點探索廣播/多播
    DISCOVER_REPLY = 0x02  # 探索回應（單播）
    HANDSHAKE = 0x03       # 跨網段直連與防重放握手
    DATA_MSG = 0x04        # 聊天訊息資料封包
    ACK = 0x05             # 可靠傳輸確認回執
    HEARTBEAT = 0x06       # 連線保活心跳
    LEAVE = 0x07           # 成員主動離開通知
    KEY_ROTATE = 0x08      # 群組成員變動之金鑰輪換通知
    PEER_EXCHANGE = 0x09   # 已知成員端點清單交換（PEX）
    IMAGE_CHUNK = 0x10
    IMAGE_ACK = 0x11


class PacketParseError(ValueError):
    """封包格式或長度不符協定規範時拋出"""


@dataclass(slots=True)
class Packet:
    packet_type: PacketType
    sender_id: bytes          # 16 Bytes Node_ID
    seq_num: int = 0          # 單調遞增封包序號
    msg_id: int = 0           # 訊息分塊識別碼
    chunk_index: int = 0      # 當前分塊索引
    total_chunks: int = 1     # 總分塊數
    nonce: bytes = b"\x00" * 12  # 12 Bytes AEAD Nonce（明文階段補零）
    payload: bytes = b""      # 酬載資料（最大 1100 Bytes）
    version: int = PROTOCOL_VERSION

    def pack(self) -> bytes:
        if len(self.sender_id) != 16:
            raise ValueError("sender_id 必須為 16 Bytes")
        if len(self.nonce) != 12:
            raise ValueError("nonce 必須為 12 Bytes")
        payload_len = len(self.payload)
        if payload_len > MAX_PAYLOAD_SIZE:
            raise ValueError(f"Payload 長度 {payload_len} 超過上限 {MAX_PAYLOAD_SIZE} Bytes")

        header = struct.pack(
            HEADER_FORMAT,
            self.version,
            int(self.packet_type),
            self.sender_id,
            self.seq_num,
            self.msg_id,
            self.chunk_index,
            self.total_chunks,
            payload_len,
            self.nonce,
        )
        return header + self.payload

    @classmethod
    def unpack(cls, raw_data: bytes) -> "Packet":
        if len(raw_data) < HEADER_SIZE:
            raise PacketParseError(f"封包長度不足標頭大小: {len(raw_data)} < {HEADER_SIZE}")

        (
            version,
            pkt_type_val,
            sender_id,
            seq_num,
            msg_id,
            chunk_index,
            total_chunks,
            payload_len,
            nonce,
        ) = struct.unpack(HEADER_FORMAT, raw_data[:HEADER_SIZE])

        if version != PROTOCOL_VERSION:
            raise PacketParseError(f"不支援的協定版本: {version}")

        try:
            pkt_type = PacketType(pkt_type_val)
        except ValueError as exc:
            raise PacketParseError(f"未知的封包類型: {pkt_type_val:#x}") from exc

        actual_payload = raw_data[HEADER_SIZE:]
        if len(actual_payload) != payload_len:
            raise PacketParseError(
                f"酬載長度不符: 標頭宣告 {payload_len} Bytes，實際收到 {len(actual_payload)} Bytes"
            )

        return cls(
            packet_type=pkt_type,
            sender_id=sender_id,
            seq_num=seq_num,
            msg_id=msg_id,
            chunk_index=chunk_index,
            total_chunks=total_chunks,
            nonce=nonce,
            payload=actual_payload,
            version=version,
        )