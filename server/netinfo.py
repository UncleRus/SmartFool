"""Сетевые адреса, по которым игру видно с других устройств.

Сервер слушает 0.0.0.0, но игроку нужно знать, какой адрес назвать остальным:
на планшете с точкой доступа это 192.168.x.1, в домашней сети — адрес из
DHCP.  Перебираем интерфейсы (Linux/Android — ioctl, остальные ОС — приём из
UDP-сокета и имя хоста) и отдаём адреса, приватные первыми.
"""
from __future__ import annotations

import socket
from typing import List

_PRIVATE_PREFIXES = ("192.168.", "10.", "172.16.", "172.17.", "172.18.", "172.19.",
                     "172.2", "172.30.", "172.31.")
# 172.16.0.0/12 — обычно докер/виртуальные сети, домашние сети чаще 192.168.*
_VIRTUAL_PREFIXES = ("172.16.", "172.17.", "172.18.", "172.19.", "172.2", "172.30.", "172.31.")

try:  # Linux, Android
    import fcntl
    import struct
except ImportError:  # Windows
    fcntl = None


def _iface_names() -> List[str]:
    """Имена интерфейсов; в Android-приложении netlink закрыт — просто пропускаем."""
    try:
        return [name for _, name in socket.if_nameindex()]
    except (OSError, AttributeError):
        return []


def _iface_address(name: str) -> str | None:
    """IPv4-адрес интерфейса через SIOCGIFADDR (только Linux/Android)."""
    if fcntl is None:
        return None
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    except OSError:
        return None
    try:
        req = struct.pack("256s", name.encode("utf-8")[:15])
        res = fcntl.ioctl(s.fileno(), 0x8915, req)  # SIOCGIFADDR
        return socket.inet_ntoa(res[20:24])
    except OSError:
        return None
    finally:
        s.close()


def _route_address() -> str | None:
    """Адрес, с которого система пошла бы наружу (пакеты не отправляются)."""
    for probe in ("192.168.255.255", "10.255.255.255", "8.8.8.8"):
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        except OSError:
            continue
        try:
            s.connect((probe, 1))
            addr = s.getsockname()[0]
            if addr and not addr.startswith("0."):
                return addr
        except OSError:
            continue
        finally:
            s.close()
    return None


def _hostname_addresses() -> List[str]:
    out: List[str] = []
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            out.append(info[4][0])
    except OSError:
        pass
    return out


def _rank(addr: str) -> tuple:
    """Домашние сети — первыми, докер/виртуалки и 169.254 — последними."""
    if addr.startswith("169.254."):
        return (3, addr)
    if addr.startswith(("192.168.", "10.")):
        return (0, addr)
    if addr.startswith(_VIRTUAL_PREFIXES):
        return (2, addr)
    if addr.startswith(_PRIVATE_PREFIXES):
        return (1, addr)
    return (2, addr)


def local_addresses() -> List[str]:
    """IPv4-адреса этой машины в локальной сети, без петли и служебных."""
    seen: List[str] = []
    for name in _iface_names():
        addr = _iface_address(name)
        if addr:
            seen.append(addr)
    for addr in [_route_address()] + _hostname_addresses():
        if addr:
            seen.append(addr)

    uniq: List[str] = []
    for addr in seen:
        if addr.startswith("127.") or addr == "0.0.0.0":
            continue
        if addr not in uniq:
            uniq.append(addr)
    uniq.sort(key=_rank)
    return uniq
