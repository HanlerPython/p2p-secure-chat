from dataclasses import dataclass, field
import os
import struct
import time
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes, hmac
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from protocol.packet import Packet

RATCHET_META_FORMAT = "!II"  # key_epoch (4B) + chain_index (4B) = 8 Bytes
RATCHET_META_SIZE = struct.calcsize(RATCHET_META_FORMAT)
MAX_SKIP_KEYS = 256
SKIPPED_KEY_TTL = 30.0


class RatchetError(ValueError):
    """金鑰棘輪狀態異常、重放索引或跳躍超限時拋出"""


class CipherIntegrityError(ValueError):
    """AES-256-GCM 解密或 AAD 完整性驗證失敗時拋出"""


def _kdf_ratchet_step(chain_key: bytes) -> tuple[bytes, bytes]:
    """單向棘輪步進：回傳 (一次性 32B Message_Key, 下一代 32B Chain_Key)"""
    h_msg = hmac.HMAC(chain_key, hashes.SHA256())
    h_msg.update(b"\x01")
    message_key = h_msg.finalize()

    h_next = hmac.HMAC(chain_key, hashes.SHA256())
    h_next.update(b"\x02")
    next_chain_key = h_next.finalize()

    return message_key, next_chain_key


def _build_header_aad(pkt: Packet) -> bytes:
    """組合封包標頭關鍵欄位作為 AES-GCM 的附加驗證資料 (AAD)，防止標頭遭竄改"""
    return struct.pack(
        "!BB16sIIHH",
        pkt.version,
        int(pkt.packet_type),
        pkt.sender_id,
        0, # 不將seq_num納入AAD
        pkt.msg_id,
        pkt.chunk_index,
        pkt.total_chunks,
    )


@dataclass(slots=True)
class SenderRatchet:
    """本機發送端單向金鑰棘輪"""

    epoch: int = 1
    chain_index: int = 0
    chain_key: bytes = field(default_factory=lambda: os.urandom(32))

    def export_state(self) -> tuple[int, int, bytes]:
        return self.epoch, self.chain_index, self.chain_key

    def next_message_key(self) -> tuple[int, int, bytes]:
        current_epoch = self.epoch
        current_idx = self.chain_index
        msg_key, next_ck = _kdf_ratchet_step(self.chain_key)
        self.chain_key = next_ck
        self.chain_index += 1
        return current_epoch, current_idx, msg_key

    def rotate_epoch(self) -> tuple[int, int, bytes]:
        """強制輪換至下一個金鑰世代（供成員離開時呼叫）"""
        self.epoch += 1
        self.chain_index = 0
        self.chain_key = os.urandom(32)
        return self.export_state()


@dataclass(slots=True)
class PeerReceiveRatchet:
    """遠端節點接收端金鑰棘輪與 Skipped Keys 暫存表"""

    epoch: int
    next_index: int
    chain_key: bytes
    skipped_keys: dict[tuple[int, int], tuple[bytes, float]] = field(default_factory=dict)

    def update_chain(self, epoch: int, chain_index: int, chain_key: bytes) -> None:
        """接收對方新的世代金鑰（例如對方因群組成員變動執行輪換後）"""
        if epoch < self.epoch:
            raise RatchetError("拒絕退回舊的金鑰世代")
        self.epoch = epoch
        self.next_index = chain_index
        self.chain_key = chain_key

    def consume_message_key(self, epoch: int, target_index: int) -> bytes:
        now = time.monotonic()

        # 1. 優先查詢是否為先前亂序預先衍生的 Skipped Key（取出即銷毀，防重放）
        cached = self.skipped_keys.pop((epoch, target_index), None)
        if cached is not None:
            return cached[0]

        # 2. 檢查世代與索引合法性
        if epoch != self.epoch:
            raise RatchetError(f"金鑰世代不符: 預期 {self.epoch}，收到 {epoch}")
        if target_index < self.next_index:
            raise RatchetError(f"拒絕重複或已過期的棘輪索引: {target_index} < {self.next_index}")

        skip_count = target_index - self.next_index
        if skip_count > MAX_SKIP_KEYS:
            raise RatchetError(f"棘輪索引跳躍過大 ({skip_count} > {MAX_SKIP_KEYS})")

        # 3. 補齊中間跳過的步驟並存入 Skipped Keys
        while self.next_index < target_index:
            mk, next_ck = _kdf_ratchet_step(self.chain_key)
            self.skipped_keys[(self.epoch, self.next_index)] = (mk, now)
            self.chain_key = next_ck
            self.next_index += 1

        # 4. 衍生目標索引的訊息金鑰並推進棘輪
        target_mk, next_ck = _kdf_ratchet_step(self.chain_key)
        self.chain_key = next_ck
        self.next_index += 1
        return target_mk

    def cleanup_expired_skipped(self) -> int:
        now = time.monotonic()
        expired = [
            key
            for key, (_, ts) in self.skipped_keys.items()
            if (now - ts) > SKIPPED_KEY_TTL
        ]
        for key in expired:
            del self.skipped_keys[key]
        return len(expired)


class GroupCipherEngine:
    """整合單向棘輪與 AES-256-GCM 的封包載荷加解密引擎"""

    def __init__(self) -> None:
        self.sender_ratchet = SenderRatchet()
        self.peer_ratchets: dict[bytes, PeerReceiveRatchet] = {}

    def register_peer_ratchet(self, peer_id: bytes, epoch: int, chain_index: int, chain_key: bytes) -> None:
        existing = self.peer_ratchets.get(peer_id)
        if existing is None:
            self.peer_ratchets[peer_id] = PeerReceiveRatchet(
                epoch=epoch, next_index=chain_index, chain_key=chain_key
            )
        else:
            existing.update_chain(epoch, chain_index, chain_key)

    def remove_peer(self, peer_id: bytes) -> None:
        self.peer_ratchets.pop(peer_id, None)

    def encrypt_packet(self, pkt: Packet, plaintext: bytes) -> None:
        """就地加密明文並填入 pkt.nonce 與 pkt.payload"""
        epoch, chain_idx, msg_key = self.sender_ratchet.next_message_key()
        nonce = os.urandom(12)
        pkt.nonce = nonce
        aad = _build_header_aad(pkt)
        ciphertext = AESGCM(msg_key).encrypt(nonce, plaintext, aad)
        pkt.payload = struct.pack(RATCHET_META_FORMAT, epoch, chain_idx) + ciphertext

    def decrypt_packet(self, pkt: Packet) -> bytes:
        """驗證 AAD 並以對應節點的單向棘輪解密 pkt.payload"""
        ratchet = self.peer_ratchets.get(pkt.sender_id)
        if ratchet is None:
            raise CipherIntegrityError("尚未建立該節點的接收端金鑰棘輪")

        if len(pkt.payload) < RATCHET_META_SIZE + 16:
            raise CipherIntegrityError("加密酬載長度不足")

        epoch, chain_idx = struct.unpack(RATCHET_META_FORMAT, pkt.payload[:RATCHET_META_SIZE])
        ciphertext = pkt.payload[RATCHET_META_SIZE:]

        msg_key = ratchet.consume_message_key(epoch, chain_idx)
        aad = _build_header_aad(pkt)
        try:
            return AESGCM(msg_key).decrypt(pkt.nonce, ciphertext, aad)
        except InvalidTag as exc:
            raise CipherIntegrityError("AES-256-GCM 驗證標籤無效（密文或標頭遭竄改）") from exc

    def cleanup_all_skipped(self) -> None:
        for ratchet in self.peer_ratchets.values():
            ratchet.cleanup_expired_skipped()