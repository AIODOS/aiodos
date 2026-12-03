"""Les travaux « native » des applications (droit engines:native) : POST /aiodos/v1/jobs avec
« engine": "native" » dépose une demande d'images ou de vidéos faites par le moteur d'AIODOS
lui-même (jobs/kinds/app_images.py) ; GET /aiodos/v1/engines décrit ce moteur et ses modèles.

Le suivi (GET, événements, pause, annulation, fichiers, liens) est celui des travaux ComfyUI
(gateway/jobs_api.py) : un travail de l'appli, quel que soit son moteur.

Lieu : ce PC et mes machines (scopes.SERVED) ; un modèle qui n'est pas prêt ici attend qu'une
de mes machines qui l'a le prenne, au plus WAIT_S, puis l'unité échoue (no_machine). Sans
« mine » permis, un modèle absent d'ici est refusé tout de suite (model_unavailable).
"""
import secrets

from aiodos import db
from aiodos.gateway import file_store, scopes
from aiodos.gateway.errors import ApiError
from aiodos.i18n import t
from aiodos.imaging import catalog
from aiodos.imaging import engine as images_engine
from aiodos.jobs import queue
from aiodos.jobs.kinds import app_images
from aiodos.jobs.models import BACKGROUND, NORMAL, URGENT

CAPABILITY = "engines:native"
WAIT_S = 3600.0
PRIORITIES = {"high": URGENT, "normal": NORMAL, "low": BACKGROUND}


def describe(circles: set) -> dict:
    """Le moteur d'AIODOS tel que l'appli le voit : est-il installé ici, et ses modèles (prêts
    ici ou non, licence acceptée ou non)."""
    here = "here" in circles
    return {"id": "native", "label": "AIODOS",
            "here": {"enabled": images_engine.folder() is not None} if here else None,
            "machines": {"here": 1 if here and images_engine.folder() is not None else 0,
                         "mine": None, "friends": None, "public": None},
            "models": app_images.describe(), "object_info": None, "recipes": 0}


def prepare(app_id: str, body: dict, where: list, max_active: int) -> dict:
    """Vérifie et met en file (dans un fil) → la ligne du travail ; ApiError sinon."""
    active = db.query_one("SELECT COUNT(*) AS n FROM jobs WHERE owner_app=? AND status IN "
                          "('queued', 'running', 'paused')", (app_id,))["n"]
    if active >= max_active:
        raise ApiError("quota_exceeded", t("gateway_jobs.active_quota", n=max_active),
                       detail={"quota": "active_jobs", "max": max_active})
    if file_store.unfetched_bytes(app_id) >= file_store.QUOTA:
        raise ApiError("quota_exceeded", t("gateway_jobs.unfetched_quota"),
                       detail={"quota": "unfetched_files"})
    try:
        params = app_images.normalize(body, app_id=app_id, where=where)
    except app_images.Invalid as exc:
        raise ApiError(exc.code, str(exc), param=exc.param, detail=exc.detail,
                       status=exc.status) from exc
    model_id = params["model"]
    if not catalog.ready(model_id) and "mine" not in where:
        raise ApiError("model_unavailable",
                       t("gateway_native.model_not_here", name=catalog.label(model_id)),
                       status=409, detail={"model": model_id, "where": where})
    if images_engine.folder() is None and "mine" not in where:
        raise ApiError("engine_unavailable", t("gateway_native.engine_missing"), status=409,
                       detail={"engine": "native", "where": where})
    reach = ",".join(c for c in where if c in scopes.SERVED[CAPABILITY])
    public_id = "job_" + secrets.token_urlsafe(12)
    job_id = queue.create_job(app_images.KIND, params,
                              PRIORITIES.get(params["priority"], NORMAL), owner_app=app_id,
                              label=params["label"], reach=reach, public_id=public_id,
                              client_ref=params["client_ref"])
    db.execute("UPDATE jobs SET wait_until=? WHERE id=?", (db.now() + WAIT_S, job_id))
    return db.query_one("SELECT * FROM jobs WHERE id=?", (job_id,))
