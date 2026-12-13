from dataclasses import dataclass
import ipaddress
import selectors
import socket
import struct
import psutil


@dataclass(frozen=True, slots=True)
class PeerEndpoint:
    ip: str
    port: int
    family: int       # socket.AF_INET 或 socket.AF_INET6
    scope_id: int = 0 # IPv6 鏈路本地位址 (fe80::) 所需的網卡介面索引

    def display(self) -> str:
        if self.family == socket.AF_INET6:
            zone = f"%{self.scope_id}" if self.scope_id else ""
            return f"[{self.ip}{zone}]:{self.port}"
        return f"{self.ip}:{self.port}"


def parse_endpoint(endpoint_str: str) -> PeerEndpoint:
    """解析 '192.168.1.5:50000' 或 '[2001:db8::1]:50000' 格式字串"""
    endpoint_str = endpoint_str.strip()
    if endpoint_str.startswith("["):
        host_part, port_str = endpoint_str[1:].split("]:", 1)
        scope_id = 0
        if "%" in host_part:
            host_part, scope_str = host_part.split("%", 1)
            scope_id = int(scope_str)
        ip_obj = ipaddress.IPv6Address(host_part)
        return PeerEndpoint(ip=str(ip_obj), port=int(port_str), family=socket.AF_INET6, scope_id=scope_id)

    host_part, port_str = endpoint_str.rsplit(":", 1)
    ip_obj = ipaddress.IPv4Address(host_part)
    return PeerEndpoint(ip=str(ip_obj), port=int(port_str), family=socket.AF_INET)


class DualStackUDP:
    BROADCAST_ADDR_V4 = "255.255.255.255"
    MULTICAST_GROUP_V6 = "ff02::1"

    def __init__(self, bind_port: int = 50000) -> None:
        self.bind_port = bind_port
        self.selector = selectors.DefaultSelector()

        # 1. 建立 IPv4 UDP Socket（支援廣播）
        self.sock4 = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock4.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        self.sock4.bind(("0.0.0.0", bind_port))
        self.sock4.setblocking(False)

        # 2. 建立純 IPv6 UDP Socket（設定 IPV6_V6ONLY=1 避免雙協定埠號衝突）
        self.sock6 = socket.socket(socket.AF_INET6, socket.SOCK_DGRAM)
        self.sock6.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
        self.sock6.bind(("::", bind_port))
        self.sock6.setblocking(False)
        self._join_ipv6_multicast()

        self.selector.register(self.sock4, selectors.EVENT_READ, data=socket.AF_INET)
        self.selector.register(self.sock6, selectors.EVENT_READ, data=socket.AF_INET6)

    def _join_ipv6_multicast(self) -> None:
        """在所有作用中的網路介面上加入 ff02::1 鏈路本地多播群組"""
        group_bin = socket.inet_pton(socket.AF_INET6, self.MULTICAST_GROUP_V6)
        for if_index, _ in socket.if_nameindex():
            if if_index <= 0:
                continue
            mreq = group_bin + struct.pack("@I", if_index)
            try:
                self.sock6.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_JOIN_GROUP, mreq)
            except OSError:
                # 忽略未啟用或虛擬迴環介面
                continue

    def _get_ipv4_broadcast_targets(self) -> set[str]:
        """計算本機所有作用中網卡的 IPv4 定向廣播位址"""
        targets = {self.BROADCAST_ADDR_V4}
        stats = psutil.net_if_stats()
        for if_name, addrs in psutil.net_if_addrs().items():
            if if_name in stats and not stats[if_name].isup:
                continue
            for addr in addrs:
                if addr.family == socket.AF_INET and addr.address and addr.netmask:
                    if addr.address.startswith("127."):
                        continue
                    try:
                        iface = ipaddress.IPv4Interface(f"{addr.address}/{addr.netmask}")
                        targets.add(str(iface.network.broadcast_address))
                    except ValueError:
                        continue
        return targets

    def broadcast_discover(self, data: bytes, target_port: int | None = None) -> None:
        """同時透過 IPv4 廣播與 IPv6 多播發送同區網探索封包"""
        port = target_port or self.bind_port

        # IPv4 定向廣播
        for bcast_ip in self._get_ipv4_broadcast_targets():
            try:
                self.sock4.sendto(data, (bcast_ip, port))
            except OSError:
                continue

        # IPv6 全介面鏈路本地多播
        for if_index, _ in socket.if_nameindex():
            if if_index <= 0:
                continue
            try:
                self.sock6.sendto(data, (self.MULTICAST_GROUP_V6, port, 0, if_index))
            except OSError:
                continue

    def send_unicast(self, data: bytes, endpoint: PeerEndpoint) -> bool:
        """向指定 IPv4 或 IPv6 端點發送單播封包"""
        try:
            if endpoint.family == socket.AF_INET6:
                self.sock6.sendto(data, (endpoint.ip, endpoint.port, 0, endpoint.scope_id))
            else:
                self.sock4.sendto(data, (endpoint.ip, endpoint.port))
            return True
        except OSError:
            return False

    def poll_receive(self, timeout: float = 0.1) -> list[tuple[bytes, PeerEndpoint]]:
        """非阻塞輪詢雙協定 Socket，回傳收到的 (位元組資料, 來源端點) 清單"""
        received: list[tuple[bytes, PeerEndpoint]] = []
        events = self.selector.select(timeout=timeout)

        for key, _ in events:
            sock: socket.socket = key.fileobj  # type: ignore[assignment]
            family: int = key.data
            while True:
                try:
                    data, addr = sock.recvfrom(4096)
                    if family == socket.AF_INET6:
                        ip_str, port, _, scope_id = addr
                        if "%" in ip_str:
                            ip_str = ip_str.split("%", 1)[0]
                        ep = PeerEndpoint(ip=ip_str, port=port, family=socket.AF_INET6, scope_id=scope_id)
                    else:
                        ip_str, port = addr
                        ep = PeerEndpoint(ip=ip_str, port=port, family=socket.AF_INET)
                    received.append((data, ep))
                except BlockingIOError:
                    break
                except ConnectionResetError:
                    # 攔截 Windows 下收到 ICMP Port Unreachable 時拋出的 WinError 10054
                    continue
                except OSError:
                    break

        return received

    def close(self) -> None:
        self.selector.unregister(self.sock4)
        self.selector.unregister(self.sock6)
        self.selector.close()
        self.sock4.close()
        self.sock6.close()