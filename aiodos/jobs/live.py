"""L'avancement en direct d'une unité qui calcule ici (les pas de sd-server : imaging/steps),
porté à ceux qui le montrent : l'unité (units.progress, lu par la passerelle des applis,
gateway/jobs_api) et le travail publié aux vues d'AIODOS (Executor.publish_job, lié au
démarrage par bind()). Sans exécuteur lié (essais, ligne de commande), l'unité seule."""
from aiodos import db
from aiodos.jobs import queue

_publish = None


def bind(publish_job) -> None:
    """publish_job(job_id, force=False) : celui de l'exécuteur (jobs/executor.py)."""
    global _publish
    _publish = publish_job


def step(unit_id: int, job_id, info: dict) -> None:
    queue.set_progress(unit_id, {"stage": "running", "at": db.now(),
                                 **{k: info.get(k) for k in ("step", "steps", "s_per_step",
                                                             "eta_s", "phase", "fraction")}})
    if _publish is not None and job_id is not None:
        try:
            _publish(job_id, force=True)
        except Exception:               # une vue qui ne suit pas n'arrête jamais le calcul
            pass
