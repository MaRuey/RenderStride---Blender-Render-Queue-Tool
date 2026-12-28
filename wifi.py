"""Opt-in local discovery. Beacons carry no credentials and grant no access."""
import ipaddress
import json
import secrets
import socket
import threading
import time

PORT = 47922
PREFIX = b'RenderStride/1 '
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

def respond(worker, alias):
    ip, port = worker.server_address
    if not local(ip):
        return
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.settimeout(.35)
    try:
        sock.bind(('',PORT))
    except OSError:
        sock.close()
        raise
    def serve():
        allowed = 0
        with sock:
            while not worker.closed:
                try:
                    data, addr = sock.recvfrom(128)
                    if not local(addr[0]) or time.monotonic()<allowed:
                        continue
                    if data.startswith(PREFIX) and len(data)==len(PREFIX)+16:
                        allowed = time.monotonic()+.15
                        sock.sendto(data + json.dumps([ip,port,getattr(worker,'public_name',alias)[:32]]).encode(),addr)
                except socket.timeout:
                    continue
                except OSError:
                    return
    threading.Thread(target=serve,daemon=True).start()

def discover():
    query = PREFIX + secrets.token_bytes(16)
    found = {}
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        sock.settimeout(.2)
        sock.sendto(query, ('255.255.255.255', PORT))
        until = time.monotonic()+1.6
        while time.monotonic()<until and len(found)<64:
            try:
                data, addr = sock.recvfrom(512)
                if not data.startswith(query) or not local(addr[0]):
                    continue
                ip, port, name = json.loads(data[len(query):])
                if ip==addr[0] and type(port)==int and 0<port<65536 and isinstance(name,str) and name.isprintable():
                    found[f'{ip}:{port}']=name[:32]
            except (socket.timeout,ValueError,TypeError):
                continue
    return found
