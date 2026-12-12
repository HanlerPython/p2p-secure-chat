from dataclasses import dataclass, field
import time
from protocol.packet import MAX_PAYLOAD_SIZE


def chunk_bytes(data: bytes, max_chunk_size: int = MAX_PAYLOAD_SIZE) -> list[bytes]:
    """將原始位元組依上限切割為多個區塊，確保單一封包低於路徑 MTU"""
    if not data:
        return [b""]
    return [data[i : i + max_chunk_size] for i in range(0, len(data), max_chunk_size)]


@dataclass(slots=True)
class _ReassemblyEntry:
    total_chunks: int
    chunks: dict[int, bytes] = field(default_factory=dict)
    created_at: float = field(default_factory=time.monotonic)


class ReassemblyBuffer:
    """接收端多訊息分塊重組緩衝區"""

    def __init__(self, expire_seconds: float = 15.0) -> None:
        self.expire_seconds = expire_seconds
        # Key: (sender_id, msg_id) -> _ReassemblyEntry
        self._buffers: dict[tuple[bytes, int], _ReassemblyEntry] = {}

    def add_chunk(
        self,
        sender_id: bytes,
        msg_id: int,
        chunk_index: int,
        total_chunks: int,
        payload: bytes,
    ) -> bytes | None:
        """
        寫入單一分塊。若該則訊息的所有分塊皆已收齊，回傳完整拼接後的 bytes；
        若尚未收齊或參數異常則回傳 None。
        """
        if total_chunks < 1 or not (0 <= chunk_index < total_chunks):
            return None

        # 單一封包未分塊時直接回傳，無需建立緩衝區狀態
        if total_chunks == 1:
            return payload

        key = (sender_id, msg_id)
        entry = self._buffers.get(key)
        if entry is None:
            entry = _ReassemblyEntry(total_chunks=total_chunks)
            self._buffers[key] = entry
        elif entry.total_chunks != total_chunks:
            return None

        entry.chunks[chunk_index] = payload

        if len(entry.chunks) == entry.total_chunks:
            del self._buffers[key]
            return b"".join(entry.chunks[i] for i in range(entry.total_chunks))

        return None

    def cleanup_expired(self) -> int:
        """清除超時未完成重組的殘留封包，回傳清除筆數"""
        now = time.monotonic()
        expired_keys = [
            key
            for key, entry in self._buffers.items()
            if (now - entry.created_at) > self.expire_seconds
        ]
        for key in expired_keys:
            del self._buffers[key]
        return len(expired_keys)