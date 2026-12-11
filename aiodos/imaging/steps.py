"""Les pas d'un calcul de sd-server, lus dans son journal (data/logs/sd-server.log).

sd-server n'en dit rien par son API (GET /sdcpp/v1/jobs/{id} : « running » du début à la
fin), mais écrit sa barre d'avancement dans sa sortie, que AIODOS recopie dans ce journal
(cluster/engine.Process, logfiles.capture) :

    |=====>          |  2/20 -  84.45s/it - ETA 26:40

Constat du 04/12/2026 (Wan 2.2 TI2V 5B, 1280 × 704, 121 images, RTX 4070 portable) : 85 s
par pas, 20 pas, et la vidéo restait à 0 % pendant une demi-heure, dans AIODOS comme dans
l'appli qui l'avait demandée ; annulée au pas 17, à quatre minutes de la fin du calcul.

Un seul calcul à la fois dans sd-server (generate._turn) : ce qui est écrit dans le journal
APRÈS la position relevée au début d'un calcul (size()) est à lui. Le journal repart de rien
à chaque lancement de sd-server : plus court que cette position, il est relu depuis le début.
Les barres de chargement des poids (« 27/27 - 727.63MB/s ») ne sont pas des pas.
"""
import re
from pathlib import Path

from aiodos import paths

TAIL = 64 * 1024             # octets relus au plus, à la fin du journal
SAMPLING_SHARE = 0.85        # part du calcul d'une unité prise par les pas (puis le décodage)
DECODING_SHARE = 0.92        # où en est l'unité pendant le décodage, qui ne dit rien

_STEP = re.compile(rb"(\d+)/(\d+) - +([\d.]+)(s/it|it/s)(?: - ETA ([\d:]+))?")


def log_file() -> Path:
    return paths.log_path().parent / "sd-server.log"


def size(path: Path | None = None) -> int:
    """La position de la fin du journal, relevée avant de lancer un calcul."""
    try:
        return (path or log_file()).stat().st_size
    except OSError:
        return 0


def _eta(text) -> int | None:
    if not text:
        return None
    try:
        parts = [int(p) for p in text.decode("ascii").split(":")]
    except ValueError:
        return None
    seconds = 0
    for p in parts:
        seconds = seconds * 60 + p
    return seconds


def read(offset: int = 0, path: Path | None = None) -> dict | None:
    """Le dernier pas écrit depuis `offset` : {"step", "steps", "s_per_step", "eta_s",
    "phase" (« sampling » ou « decoding », une fois le dernier pas fait), "fraction" (part
    de l'unité faite, estimée)} ; None s'il n'y en a pas encore (chargement du modèle)."""
    where = path or log_file()
    try:
        total = where.stat().st_size
        start = offset if 0 <= offset <= total else 0      # relancé : journal neuf
        start = max(start, total - TAIL)
        with open(where, "rb") as f:
            f.seek(start)
            data = f.read()
    except OSError:
        return None
    found = None
    for found in _STEP.finditer(data):
        pass
    if found is None:
        return None
    step, steps = int(found.group(1)), int(found.group(2))
    if steps <= 0 or step > steps:
        return None
    speed = float(found.group(3))
    per_step = speed if found.group(4) == b"s/it" else (1 / speed if speed else None)
    decoding = step >= steps
    return {"step": step, "steps": steps,
            "s_per_step": round(per_step, 2) if per_step else None,
            "eta_s": 0 if decoding else _eta(found.group(5)),
            "phase": "decoding" if decoding else "sampling",
            "fraction": DECODING_SHARE if decoding else round(SAMPLING_SHARE * step / steps, 4)}
