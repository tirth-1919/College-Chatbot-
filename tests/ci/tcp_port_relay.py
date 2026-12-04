import socket
import sys
import threading


def _copy(source: socket.socket, destination: socket.socket) -> None:
    try:
        while True:
            data = source.recv(65536)
            if not data:
                break
            destination.sendall(data)
    except OSError:
        pass
    finally:
        try:
            destination.shutdown(socket.SHUT_WR)
        except OSError:
            pass


def _relay(client: socket.socket, target_host: str, target_port: int) -> None:
    try:
        upstream = socket.create_connection((target_host, target_port), timeout=5)
        upstream.settimeout(None)
    except OSError:
        client.close()
        return

    with client, upstream:
        client_to_upstream = threading.Thread(
            target=_copy, args=(client, upstream), daemon=True
        )
        client_to_upstream.start()
        _copy(upstream, client)
        client_to_upstream.join()


def _serve(listen_port: int, target_host: str, target_port: int) -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.bind(("0.0.0.0", listen_port))
        listener.listen(128)
        while True:
            client, _ = listener.accept()
            threading.Thread(
                target=_relay,
                args=(client, target_host, target_port),
                daemon=True,
            ).start()


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit("Expected listen port, target host, and target port.")
    _serve(int(sys.argv[1]), sys.argv[2], int(sys.argv[3]))
