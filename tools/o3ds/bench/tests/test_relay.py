"""Offline proxy integration tests. Both ends live in this process."""
import contextlib
import http.client
import io
from pathlib import Path
import socket
import sys
import threading
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "host"))
import relay

IP = "192.168.50.22"
HOST = "cdn.erista.me"


@contextlib.contextmanager
def session(address=IP):
    pc, client = socket.socketpair()
    upstream, origin = socket.socketpair()
    for sock in (pc, client, upstream, origin):
        sock.settimeout(3)
    log = io.StringIO()
    errors = []

    def serve():
        try:
            with pc:
                relay.serve_client(pc, (address, 31000), IP)
        except Exception as exc:
            errors.append(exc)

    with upstream, patch.object(relay, "connect_upstream", return_value=upstream) as connect, \
            contextlib.redirect_stdout(log), contextlib.redirect_stderr(log):
        worker = threading.Thread(target=serve, daemon=True)
        worker.start()
        try:
            with client, origin:
                yield client, origin, connect
        finally:
            worker.join(4)
        if worker.is_alive():
            raise AssertionError("Relay did not stop after disconnect")
        if errors:
            raise errors[0]
        if "private-path" in log.getvalue() or "token123" in log.getvalue():
            raise AssertionError("Relay logged private data")


class RelayTest(unittest.TestCase):
    def test_http(self):
        for method, body in (("GET", b""), ("POST", b"test\x00\xff")):
            with self.subTest(method=method), session() as (client, origin, connect):
                path = "/private-path?key=token123"
                header = (f"{method} http://{HOST}{path} HTTP/1.1\r\nHost: {HOST}\r\n"
                          "Proxy-Authorization: Basic token123\r\n"
                          "Proxy-Connection: keep-alive\r\n")
                if body:
                    header += f"Content-Length: {len(body)}\r\n"
                else:
                    header += "Range: bytes=123-\r\n"
                client.sendall(header.encode() + b"\r\n" + body)
                with origin.makefile("rb") as reader:
                    self.assertEqual(reader.readline().split()[:2], [method.encode(), path.encode()])
                    headers = http.client.parse_headers(reader)
                    self.assertEqual(headers["Host"], HOST)
                    if method == "GET":
                        self.assertEqual(headers["Range"], "bytes=123-")
                    self.assertNotIn("Proxy-Authorization", headers)
                    self.assertNotIn("Proxy-Connection", headers)
                    if body:
                        self.assertEqual(int(headers["Content-Length"]), len(body))
                        self.assertEqual(reader.read(len(body)), body)
                connect.assert_called_once_with(HOST, 80)
                data = bytes(range(256)) * 257
                reply = "200 OK" if body else "206 Partial Content"
                info = "" if body else f"Content-Range: bytes 123-{122+len(data)}/*\r\n"
                origin.sendall(f"HTTP/1.1 {reply}\r\n{info}Content-Length: {len(data)}\r\n\r\n".encode() + data)
                origin.shutdown(socket.SHUT_WR)
                with http.client.HTTPResponse(client) as response:
                    response.begin()
                    self.assertEqual(response.status, 200 if body else 206)
                    if not body:
                        self.assertEqual(response.getheader("Content-Range"), f"bytes 123-{122+len(data)}/*")
                    self.assertEqual(response.read(), data)
                self.assertEqual(client.recv(1), b"")

    def test_tunnel(self):
        with session() as (client, origin, connect):
            client.sendall(f"CONNECT {HOST}:443 HTTP/1.1\r\nHost: {HOST}:443\r\n\r\n".encode())
            with client.makefile("rb") as reader, origin.makefile("rb") as peer:
                self.assertEqual(reader.readline().split()[1], b"200")
                http.client.parse_headers(reader)
                connect.assert_called_once_with(HOST, 443)
                data = b"\x16\x03\x01\x00\x08token123"
                client.sendall(data)
                self.assertEqual(peer.read(len(data)), data)
                origin.sendall(data[::-1])
                self.assertEqual(reader.read(len(data)), data[::-1])

    def test_other_device(self):
        with session("192.168.50.23") as (client, _, connect):
            self.assertEqual(client.recv(200), b"")
            connect.assert_not_called()

    def test_rejected_requests(self):
        for request in ("GET http://other.example/ HTTP/1.1", "GET http://cdn.erista.me:8080/ HTTP/1.1",
                        "CONNECT other.example:443 HTTP/1.1", "CONNECT cdn.erista.me:80 HTTP/1.1",
                        "GET http:// HTTP/1.1", "malformed"):
            with self.subTest(request=request), session() as (client, _, connect):
                host = request.split()[1].removeprefix("http://").rstrip("/") if " " in request else HOST
                host = host or HOST
                client.sendall(f"{request}\r\nHost: {host}\r\n\r\n".encode())
                with client.makefile("rb") as reader:
                    self.assertRegex(reader.readline(), rb"^HTTP/1\.[01] 4\d\d\b")
                connect.assert_not_called()

    def test_large_transfer(self):
        # A slow reader must not truncate the response when the queue fills.
        with session() as (client, origin, _):
            client.sendall(f"GET http://{HOST}/large HTTP/1.1\r\nHost: {HOST}\r\n\r\n".encode())
            with origin.makefile("rb") as peer:
                self.assertIn(b"/large", peer.readline())
                http.client.parse_headers(peer)
            data = bytes(range(256)) * (2 * relay.DOWN_BUFFER // 256 + 1)

            def push():
                origin.sendall(f"HTTP/1.1 200 OK\r\nContent-Length: {len(data)}\r\n\r\n".encode())
                origin.sendall(data)
                origin.shutdown(socket.SHUT_WR)

            sender = threading.Thread(target=push, daemon=True)
            sender.start()
            with http.client.HTTPResponse(client) as response:
                response.begin()
                self.assertTrue(response.read() == data)
            sender.join(3)
            self.assertFalse(sender.is_alive())

    def test_only_private_console_and_public_upstream(self):
        for ip in ["0.0.0.0", "127.0.0.1", "8.8.8.8", "169.254.1.2", "::1"]:
            with self.assertRaises(ValueError):
                relay.lan_ip(ip)
        self.assertEqual(relay.lan_ip(IP), IP)
        addresses = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, 443))
                     for ip in ("10.0.0.1", "127.0.0.1", "224.0.0.1", "169.254.169.254")]
        with patch.object(socket, "getaddrinfo", return_value=addresses), \
                patch.object(socket, "socket") as opened:
            with self.assertRaises(OSError):
                relay.connect_upstream(HOST, 443)
            opened.assert_not_called()

    def test_disallowed_headers(self):
        for line in ("Transfer-Encoding: chunked", "Host: other.example", "Content-Length: 2000000",
                     "Content-Length: 0\r\nContent-Length: 0", "X: a\nY: b"):
            with self.subTest(line=line), session() as (client, _, connect):
                client.sendall(f"POST http://{HOST}/ HTTP/1.1\r\n{line}\r\n\r\n".encode())
                self.assertTrue(client.recv(256).startswith(b"HTTP/1.1 4"))
                connect.assert_not_called()

    def test_loopback_server(self):
        with relay.Relay(("127.0.0.1", 0), "127.0.0.1") as listener:
            listener.timeout = 3
            with patch.object(relay, "connect_upstream", side_effect=OSError()), \
                    contextlib.redirect_stdout(io.StringIO()):
                worker = threading.Thread(target=listener.handle_request, daemon=True)
                worker.start()
                with socket.create_connection(listener.server_address, timeout=3) as client:
                    client.sendall(f"GET http://{HOST}/ HTTP/1.1\r\nHost: {HOST}\r\n\r\n".encode())
                    with http.client.HTTPResponse(client) as response:
                        response.begin()
                        self.assertEqual(response.status, 502)
                worker.join(4)
                self.assertFalse(worker.is_alive())
