"""Relay a local PostgreSQL connection through a TLS Route."""

import os
import socket
import ssl
import sys
import threading

route_host = sys.argv[1]
context = ssl.create_default_context()
ca_bundle = "/var/trusted-ca/ca.crt"
if os.path.isfile(ca_bundle):
    context.load_verify_locations(cafile=ca_bundle)

def relay(source, destination):
    try:
        while data := source.recv(65536):
            destination.sendall(data)
    except OSError:
        pass
    finally:
        try:
            destination.shutdown(socket.SHUT_WR)
        except OSError:
            pass

def handle(connection):
    try:
        upstream = socket.create_connection((route_host, 443))
        upstream = context.wrap_socket(upstream, server_hostname=route_host)
    except Exception as error:
        print(f"DB tunnel connection failed: {error}", flush=True)
        connection.close()
        return
    first = threading.Thread(target=relay, args=(connection, upstream), daemon=True)
    second = threading.Thread(target=relay, args=(upstream, connection), daemon=True)
    first.start()
    second.start()
    first.join()
    second.join()
    connection.close()
    upstream.close()

listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
listener.bind(("127.0.0.1", 5432))
listener.listen(20)
while True:
    connection, _ = listener.accept()
    threading.Thread(target=handle, args=(connection,), daemon=True).start()
