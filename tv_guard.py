#!/usr/bin/env python3
"""Vigia do Mídia na TV: impede o notebook de suspender (inclusive ao fechar a tampa)
somente enquanto a TV estiver assistindo ou um vídeo estiver sendo convertido.

Volta ao normal alguns minutos depois que a transmissão termina. Se a bateria
ficar muito baixa, libera a suspensão para proteger o notebook.
Roda como serviço do usuário: tv-midia-guard.service
"""
import glob
import os
import signal
import subprocess
import sys
import time

PORTS = (8200, 8201)
LIGHT_DIR = os.path.expanduser("~/.local/share/tv-midia/Versões leves")
CHECK_EVERY = 10      # segundos
GRACE = 180           # segundos mantendo acordado depois que a transmissão para
MIN_BATTERY = 10      # % abaixo da qual libera a suspensão (na bateria)


def log(msg):
    print(msg, flush=True)


def local_ips():
    out = subprocess.run(["ip", "-o", "addr"], capture_output=True, text=True).stdout
    ips = {"127.0.0.1", "::1"}
    for line in out.splitlines():
        parts = line.split()
        if len(parts) > 3:
            ips.add(parts[3].split("/")[0])
    return ips


def watching():
    flt = " or ".join(f"sport = :{p}" for p in PORTS)
    out = subprocess.run(["ss", "-Htn", "state", "established", f"( {flt} )"],
                         capture_output=True, text=True).stdout
    mine = local_ips()
    for line in out.splitlines():
        cols = line.split()
        if cols and cols[-1].rsplit(":", 1)[0].strip("[]") not in mine:
            return True
    return False


def converting():
    now = time.time()
    for f in glob.glob(os.path.join(glob.escape(LIGHT_DIR), "*.part")):
        try:
            if now - os.path.getmtime(f) < 60:
                return True
        except OSError:
            pass
    return False


def battery_low():
    for bat in glob.glob("/sys/class/power_supply/BAT*"):
        try:
            cap = int(open(os.path.join(bat, "capacity")).read())
            status = open(os.path.join(bat, "status")).read().strip()
        except (OSError, ValueError):
            continue
        if status == "Discharging" and cap <= MIN_BATTERY:
            return True
    return False


class Inhibitor:
    def __init__(self):
        self.proc = None

    @property
    def held(self):
        return self.proc is not None and self.proc.poll() is None

    def hold(self, why):
        if self.held:
            return
        self.proc = subprocess.Popen([
            "systemd-inhibit", "--what=handle-lid-switch:sleep:idle", "--who=Mídia na TV",
            f"--why={why}", "--mode=block", "sleep", "infinity"])
        log("segurando a suspensão: " + why)

    def release(self, why):
        if self.held:
            self.proc.terminate()
            self.proc.wait(timeout=5)
            log("suspensão liberada: " + why)
        self.proc = None


def main():
    inh = Inhibitor()

    def stop(*_):
        inh.release("vigia encerrado")
        sys.exit(0)
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)

    last_active = 0.0
    while True:
        tv, conv = watching(), converting()
        if tv or conv:
            last_active = time.time()
        if battery_low():
            inh.release("bateria baixa")
        elif time.time() - last_active < GRACE:
            inh.hold("A TV está assistindo" if tv else "Convertendo vídeo" if conv
                     else "Transmissão terminou há pouco")
        else:
            inh.release("nada transmitindo")
        time.sleep(CHECK_EVERY)


if __name__ == "__main__":
    main()
