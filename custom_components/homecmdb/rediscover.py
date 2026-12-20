"""Rediscover one item: is it there, and what do the sources say now.

Only the item's own addresses are contacted. A TCP connection attempt on a
few common ports tells whether a host is up: an answer of any kind (also
"connection refused") means something is there. Nothing is sent after the
connection is made, and Home Assistant integrations are not asked to poll
their devices (cloud services count every request).
"""

from __future__ import annotations

import asyncio
import contextlib
import ipaddress

PROBE_PORTS = (80, 443, 22, 53, 8080, 8443, 554, 1883, 5000, 9000)
PROBE_TIMEOUT = 2.0


async def _answers(ip: str, port: int, timeout: float) -> bool:
    try:
        _reader, writer = await asyncio.wait_for(
            asyncio.open_connection(ip, port), timeout
        )
    except ConnectionRefusedError:
        return True  # the host itself said no: it is there
    except (OSError, TimeoutError):
        return False
    writer.close()
    with contextlib.suppress(OSError):
        await writer.wait_closed()
    return True


def probe_addresses(ips: list[str]) -> list[str]:
    """The addresses worth trying: IPv4 first, no link-local IPv6."""
    result: list[str] = []
    for text in ips:
        try:
            ip = ipaddress.ip_address(text.split("%", 1)[0])
        except ValueError:
            continue
        if ip.is_link_local or ip.is_multicast or ip.is_unspecified:
            continue
        result.append(str(ip))
    return sorted(dict.fromkeys(result), key=lambda a: ":" in a)


async def probe_host(
    ips: list[str], ports: tuple[int, ...] = PROBE_PORTS, timeout: float = PROBE_TIMEOUT
) -> str | None:
    """The first address of ``ips`` that answers on any port, else None."""
    for ip in probe_addresses(ips):
        tasks = [asyncio.create_task(_answers(ip, port, timeout)) for port in ports]
        try:
            for done in asyncio.as_completed(tasks):
                if await done:
                    return ip
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
    return None
