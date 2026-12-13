from dataclasses import dataclass
import hashlib
import os
import struct
from cryptography.exceptions import InvalidSignature, InvalidTag
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)
from cryptography.hazmat.primitives.asymmetric.x25519 import (
    X25519PrivateKey,
    X25519PublicKey,
)
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

HS_STEP_1 = 0x01  # Initiator -> Responder: Ed25519_Pub + X25519_Pub + Nonce_A
HS_STEP_2 = 0x02  # Responder -> Initiator: Ed25519_Pub + X25519_Pub + Nonce_B + Nonce_A + Enc_Key_B + Sig_B
HS_STEP_3 = 0x03  # Initiator -> Responder: Nonce_B + Enc_Key_A + Sig_A

SENDER_KEY_STRUCT = "!II32s"  # epoch (4B) + chain_index (4B) + chain_key (32B) = 40 Bytes


class HandshakeError(ValueError):
    """握手簽章驗證失敗、Nonce 不符或資料格式錯誤時拋出"""


@dataclass(slots=True)
class _PendingHandshake:
    role: str  # "initiator" 或 "responder"
    eph_priv: X25519PrivateKey
    eph_pub_bytes: bytes
    local_nonce: bytes
    peer_ed_pub: Ed25519PublicKey | None = None
    peer_eph_pub_bytes: bytes = b""
    peer_nonce: bytes = b""
    pairwise_key: bytes = b""


class NodeIdentity:
    """節點長期身分金鑰管理與三向防重放認證握手"""

    def __init__(self, room_id: str) -> None:
        self.room_id = room_id
        self.ed_priv = Ed25519PrivateKey.generate()
        self.ed_pub_bytes = self.ed_priv.public_key().public_bytes(
            encoding=serialization.Encoding.Raw,
            format=serialization.PublicFormat.Raw,
        )
        # 將 16 Bytes Node_ID 與 Ed25519 公鑰進行密碼學綁定
        self.node_id = hashlib.blake2b(self.ed_pub_bytes, digest_size=16).digest()

        self._pending: dict[bytes, _PendingHandshake] = {}
        self.pairwise_keys: dict[bytes, bytes] = {}  # 已認證節點的 32B AES-256 成對通道金鑰

    @staticmethod
    def verify_node_id(node_id: bytes, ed_pub_bytes: bytes) -> bool:
        expected = hashlib.blake2b(ed_pub_bytes, digest_size=16).digest()
        return expected == node_id

    def is_authenticated(self, peer_id: bytes) -> bool:
        return peer_id in self.pairwise_keys

    def has_pending(self, peer_id: bytes) -> bool:
        return peer_id in self._pending

    def remove_peer(self, peer_id: bytes) -> None:
        self._pending.pop(peer_id, None)
        self.pairwise_keys.pop(peer_id, None)

    def _derive_pairwise_key(
        self,
        eph_priv: X25519PrivateKey,
        peer_eph_pub_bytes: bytes,
        nonce_initiator: bytes,
        nonce_responder: bytes,
    ) -> bytes:
        peer_pub = X25519PublicKey.from_public_bytes(peer_eph_pub_bytes)
        shared_secret = eph_priv.exchange(peer_pub)
        salt = nonce_initiator + nonce_responder
        return HKDF(
            algorithm=hashes.SHA256(),
            length=32,
            salt=salt,
            info=b"p2p-secure-chat-pairwise-v1",
        ).derive(shared_secret)

    def encrypt_sender_key_for_peer(
        self,
        peer_id: bytes,
        epoch: int,
        chain_index: int,
        chain_key: bytes,
    ) -> tuple[bytes, bytes]:
        """使用與指定節點的成對通道金鑰，以 AES-256-GCM 加密自身群組發送鏈金鑰"""
        pairwise_key = self.pairwise_keys[peer_id]
        enc_nonce = os.urandom(12)
        plain = struct.pack(SENDER_KEY_STRUCT, epoch, chain_index, chain_key)
        aad = self.node_id + peer_id + self.room_id.encode("utf-8")
        ciphertext = AESGCM(pairwise_key).encrypt(enc_nonce, plain, aad)
        return enc_nonce, ciphertext

    def decrypt_sender_key_from_peer(
        self,
        peer_id: bytes,
        enc_nonce: bytes,
        ciphertext: bytes,
        pairwise_key: bytes | None = None,
    ) -> tuple[int, int, bytes]:
        key = pairwise_key if pairwise_key is not None else self.pairwise_keys[peer_id]
        aad = peer_id + self.node_id + self.room_id.encode("utf-8")
        try:
            plain = AESGCM(key).decrypt(enc_nonce, ciphertext, aad)
        except InvalidTag as exc:
            raise HandshakeError("成對通道金鑰分發解密失敗（GCM 驗證標籤無效）") from exc
        return struct.unpack(SENDER_KEY_STRUCT, plain)

    def create_step1(self, peer_id: bytes) -> bytes:
        """發起端建立 HS_STEP_1 握手請求酬載"""
        eph_priv = X25519PrivateKey.generate()
        eph_pub_bytes = eph_priv.public_key().public_bytes(
            encoding=serialization.Encoding.Raw,
            format=serialization.PublicFormat.Raw,
        )
        nonce_a = os.urandom(16)
        self._pending[peer_id] = _PendingHandshake(
            role="initiator",
            eph_priv=eph_priv,
            eph_pub_bytes=eph_pub_bytes,
            local_nonce=nonce_a,
        )
        return bytes([HS_STEP_1]) + self.ed_pub_bytes + eph_pub_bytes + nonce_a

    def process_handshake(
        self,
        peer_id: bytes,
        payload: bytes,
        local_sender_state: tuple[int, int, bytes],
    ) -> tuple[bytes | None, tuple[int, int, bytes] | None]:
        """
        處理收到的 HANDSHAKE 封包酬載。
        回傳 (需回覆的握手酬載或 None, 解析出的對方發送鏈金鑰狀態或 None)。
        """
        if not payload:
            raise HandshakeError("握手封包酬載為空")

        step = payload[0]
        room_bytes = self.room_id.encode("utf-8")

        if step == HS_STEP_1:
            if len(payload) != 1 + 32 + 32 + 16:
                raise HandshakeError("HS_STEP_1 長度不符")

            peer_ed_bytes = payload[1:33]
            peer_x_bytes = payload[33:65]
            nonce_a = payload[65:81]

            if not self.verify_node_id(peer_id, peer_ed_bytes):
                raise HandshakeError("對方 Node_ID 與 Ed25519 公鑰雜湊不符")

            # 若雙方同時發起握手，以 Node_ID 較小者作為 Initiator 打破對稱僵局
            existing = self._pending.get(peer_id)
            if existing and existing.role == "initiator" and self.node_id < peer_id:
                return None, None

            eph_priv_b = X25519PrivateKey.generate()
            eph_pub_b = eph_priv_b.public_key().public_bytes(
                encoding=serialization.Encoding.Raw,
                format=serialization.PublicFormat.Raw,
            )
            nonce_b = os.urandom(16)
            pairwise_key = self._derive_pairwise_key(eph_priv_b, peer_x_bytes, nonce_a, nonce_b)

            # 暫時寫入成對金鑰以加密本機當前的發送端棘輪狀態
            self.pairwise_keys[peer_id] = pairwise_key
            epoch, chain_idx, chain_key = local_sender_state
            enc_nonce_b, enc_key_b = self.encrypt_sender_key_for_peer(peer_id, epoch, chain_idx, chain_key)
            del self.pairwise_keys[peer_id]

            transcript = (
                b"HS2"
                + room_bytes
                + peer_id
                + self.node_id
                + peer_x_bytes
                + eph_pub_b
                + nonce_a
                + nonce_b
                + enc_nonce_b
                + enc_key_b
            )
            sig_b = self.ed_priv.sign(transcript)

            self._pending[peer_id] = _PendingHandshake(
                role="responder",
                eph_priv=eph_priv_b,
                eph_pub_bytes=eph_pub_b,
                local_nonce=nonce_b,
                peer_ed_pub=Ed25519PublicKey.from_public_bytes(peer_ed_bytes),
                peer_eph_pub_bytes=peer_x_bytes,
                peer_nonce=nonce_a,
                pairwise_key=pairwise_key,
            )

            reply = (
                bytes([HS_STEP_2])
                + self.ed_pub_bytes
                + eph_pub_b
                + nonce_b
                + nonce_a
                + enc_nonce_b
                + enc_key_b
                + sig_b
            )
            return reply, None

        elif step == HS_STEP_2:
            if len(payload) != 1 + 32 + 32 + 16 + 16 + 12 + 56 + 64:
                raise HandshakeError("HS_STEP_2 長度不符")

            state = self._pending.get(peer_id)
            if state is None or state.role != "initiator":
                raise HandshakeError("收到非預期的 HS_STEP_2")

            peer_ed_bytes = payload[1:33]
            peer_x_bytes = payload[33:65]
            nonce_b = payload[65:81]
            echoed_nonce_a = payload[81:97]
            enc_nonce_b = payload[97:109]
            enc_key_b = payload[109:165]
            sig_b = payload[165:229]

            if echoed_nonce_a != state.local_nonce:
                raise HandshakeError("Challenge Nonce 不符，疑似重放攻擊")
            if not self.verify_node_id(peer_id, peer_ed_bytes):
                raise HandshakeError("對方 Node_ID 與 Ed25519 公鑰雜湊不符")

            transcript_b = (
                b"HS2"
                + room_bytes
                + self.node_id
                + peer_id
                + state.eph_pub_bytes
                + peer_x_bytes
                + state.local_nonce
                + nonce_b
                + enc_nonce_b
                + enc_key_b
            )
            peer_ed_pub = Ed25519PublicKey.from_public_bytes(peer_ed_bytes)
            try:
                peer_ed_pub.verify(sig_b, transcript_b)
            except InvalidSignature as exc:
                raise HandshakeError("HS_STEP_2 數位簽章驗證失敗") from exc

            pairwise_key = self._derive_pairwise_key(
                state.eph_priv, peer_x_bytes, state.local_nonce, nonce_b
            )
            peer_sender_state = self.decrypt_sender_key_from_peer(
                peer_id, enc_nonce_b, enc_key_b, pairwise_key=pairwise_key
            )

            self.pairwise_keys[peer_id] = pairwise_key
            del self._pending[peer_id]

            epoch, chain_idx, chain_key = local_sender_state
            enc_nonce_a, enc_key_a = self.encrypt_sender_key_for_peer(peer_id, epoch, chain_idx, chain_key)
            transcript_a = (
                b"HS3"
                + room_bytes
                + self.node_id
                + peer_id
                + state.eph_pub_bytes
                + peer_x_bytes
                + state.local_nonce
                + nonce_b
                + enc_nonce_a
                + enc_key_a
            )
            sig_a = self.ed_priv.sign(transcript_a)
            reply = bytes([HS_STEP_3]) + nonce_b + enc_nonce_a + enc_key_a + sig_a
            return reply, peer_sender_state

        elif step == HS_STEP_3:
            if len(payload) != 1 + 16 + 12 + 56 + 64:
                raise HandshakeError("HS_STEP_3 長度不符")

            state = self._pending.get(peer_id)
            if state is None or state.role != "responder" or state.peer_ed_pub is None:
                raise HandshakeError("收到非預期的 HS_STEP_3")

            echoed_nonce_b = payload[1:17]
            enc_nonce_a = payload[17:29]
            enc_key_a = payload[29:85]
            sig_a = payload[85:149]

            if echoed_nonce_b != state.local_nonce:
                raise HandshakeError("Challenge Nonce 不符，疑似重放攻擊")

            transcript_a = (
                b"HS3"
                + room_bytes
                + peer_id
                + self.node_id
                + state.peer_eph_pub_bytes
                + state.eph_pub_bytes
                + state.peer_nonce
                + state.local_nonce
                + enc_nonce_a
                + enc_key_a
            )
            try:
                state.peer_ed_pub.verify(sig_a, transcript_a)
            except InvalidSignature as exc:
                raise HandshakeError("HS_STEP_3 數位簽章驗證失敗") from exc

            peer_sender_state = self.decrypt_sender_key_from_peer(
                peer_id, enc_nonce_a, enc_key_a, pairwise_key=state.pairwise_key
            )
            self.pairwise_keys[peer_id] = state.pairwise_key
            del self._pending[peer_id]
            return None, peer_sender_state

        raise HandshakeError(f"未知的握手階段代碼: {step}")