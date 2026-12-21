# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Giovanni Manzoni
"""Forward a new unix socket to an existing one: socket_proxy.py LISTEN TARGET (see action.yml).

The runner ends the process together with the job.
"""

from __future__ import annotations

import contextlib
import socket
import sys
import threading


def pump(source: socket.socket, sink: socket.socket) -> None:
    """Copy one direction to its end, then pass the end on (docker run -i needs the half close)."""
    with contextlib.suppress(OSError):
        while data := source.recv(65536):
            sink.sendall(data)
    with contextlib.suppress(OSError):
        sink.shutdown(socket.SHUT_WR)


def relay(client: socket.socket, target: str) -> None:
    """Join one client connection to a new connection to the target socket."""
    with client, socket.socket(socket.AF_UNIX) as server:
        server.connect(target)
        answer = threading.Thread(target=pump, args=(server, client))
        answer.start()
        pump(client, server)
        answer.join()


def main(listen: str, target: str) -> None:
    with socket.socket(socket.AF_UNIX) as listener:
        listener.bind(listen)
        listener.listen()
        while True:
            client, _ = listener.accept()
            threading.Thread(target=relay, args=(client, target), daemon=True).start()


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
