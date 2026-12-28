"""Local IPv4 adapter selection for direct pairing."""
import ipaddress, socket

RANGES = tuple(ipaddress.ip_network(x) for x in ('192.168.0.0/16','172.16.0.0/12','10.0.0.0/8'))

def local(ip):
    try:
        a = ipaddress.IPv4Address(ip)
        return any(a in net for net in RANGES)
    except ValueError:
        return False

def adapters():
    try:
        return list(dict.fromkeys(ip for ip in socket.gethostbyname_ex(socket.gethostname())[2] if local(ip)))
    except OSError:
        return []
