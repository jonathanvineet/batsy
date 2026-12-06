"""The printer's USB port on the HP, for Batsy on the laptop (batsy/printhost.py). Runs on the HP:

    python3 ~/batsy-print/bridge.py          (port 8771 on the cable address)

One TCP client at a time gets the raw serial line (temperatures, preheat, filament loading: Batsy's usual commands).
The port is opened only while that client is connected, with DTR held low so the printer's board never restarts,
and never while a print is streaming here (batsy.printstream owns the port then).
"""
import json
import os
import socket
import subprocess
import threading
import time
from pathlib import Path

import serial

HOME = Path.home() / "batsy-print"
STATUS = HOME / "data" / "print_status.json"
LISTEN = (os.environ.get("BRIDGE_HOST", "10.10.10.4"), int(os.environ.get("BRIDGE_PORT", "8771")))


def port() -> str:
    links = sorted(Path("/dev/serial/by-id").glob("*1a86*")) if Path("/dev/serial/by-id").exists() else []
    return str(links[0].resolve()) if links else "/dev/ttyUSB0"


def printing() -> bool:
    try:
        st = json.loads(STATUS.read_text())
        os.kill(int(st["pid"]), 0)
        return st.get("state") in ("printing", "paused", "starting")
    except (OSError, ValueError, KeyError, TypeError):
        return False


def serve(conn: socket.socket) -> None:
    if printing():
        conn.close()
        return
    dev = port()
    subprocess.run(["stty", "-F", dev, "-hupcl"], capture_output=True)  # closing never restarts the board
    s = serial.Serial()
    s.port, s.baudrate, s.timeout = dev, 115200, 0.05
    s.dtr = s.rts = False
    try:
        s.open()
    except serial.SerialException:
        conn.close()
        return
    conn.settimeout(0.05)
    try:
        while True:
            data = s.read(4096)
            if data:
                conn.sendall(data)
            try:
                got = conn.recv(4096)
                if not got:
                    break
                s.write(got)
            except socket.timeout:
                pass
            if printing():  # a print started here: it owns the port now
                break
    except OSError:
        pass
    finally:
        s.close()
        conn.close()


def main() -> None:
    srv = socket.socket()
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(LISTEN)
    srv.listen(1)
    busy = threading.Lock()
    while True:
        conn, _ = srv.accept()
        if not busy.acquire(blocking=False):  # one client at a time
            conn.close()
            continue

        def run(c=conn):
            try:
                serve(c)
            finally:
                busy.release()

        threading.Thread(target=run, daemon=True).start()


if __name__ == "__main__":
    main()
