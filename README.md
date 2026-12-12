# P2P Secure Chat

基於 Reliable UDP 與端對端加密之去中心化多人點對點聊天系統。

## 核心架構
- **網路連線**：Full Mesh 全網狀拓撲（同區網 Dual Stack 廣播/多播探索；跨網段純 IPv6 全球單播直連）
- **可靠傳輸**：自訂二進位標頭、Sequence Number、ACK 回執、RTO 超時重傳與應用層 UDP 分塊（1100 Bytes 上限）
- **資訊安全**：X25519 金鑰交換、Ed25519 數位簽章、AES-256-GCM 認證加密、單向金鑰棘輪與成員離開強制輪換

## 環境建置
```bash
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt