"""Travail « native » d'une application : les images et vidéos d'AIODOS lui-même (son moteur,
stable-diffusion.cpp : Wan 2.1 et 2.2, MiniMax H3, FLUX…), demandées par une appli (droit
engines:native, gateway/native_jobs.py), et rendues comme les fichiers d'un travail ComfyUI
(gateway/file_store.py) : l'appli les récupère, rien n'entre dans la galerie d'AIODOS.

Le calcul est celui des créations d'AIODOS (jobs/kinds/images.py : mêmes réglages vérifiés,
mêmes bornes, même calcul ici ou chez une de mes machines qui a le modèle aux mêmes
empreintes) ; seule change la fin : le fichier va à l'appli. Ce PC et mes machines
seulement (mine_only, sans exception pour les amis : une appli peut envoyer des fiches et des
visages).

Demande de Matthieu (30/11/2026) : générer avec Wan 2.2 depuis PANDORA, par AIODOS.
"""
import hashlib
import json
import secrets

from aiodos import db, i18n, paths, settings
from aiodos.i18n import t
from aiodos.imaging import catalog
from aiodos.jobs.kinds import images
from aiodos.jobs.registry import UnitSpec, register_job_kind, register_portable

KIND = "native"
TASK = "generate_native_app"
ENGINE = "native"
MAX_COUNT = 8


class Invalid(ValueError):
    """Une demande refusée : code d'erreur de l'API, message pour l'utilisateur, détail."""

    def __init__(self, code, message, param=None, detail=None, status=400):
        super().__init__(message)
        self.code, self.param, self.detail, self.status = code, param, detail, status


# ------------------------------------------------------------------ le catalogue
def describe_model(model_id: str) -> dict:
    """Un modèle d'AIODOS tel que l'appli le voit : de quoi construire sa demande (tailles,
    durées, pas), sa licence et si elle est acceptée, et s'il est prêt ici."""
    spec = catalog.model(model_id)
    video = catalog.is_video(model_id)
    found = {
        # « name » : la clé que les clients lisent pour tout modèle de moteur (EngineModel)
        "id": model_id, "name": model_id, "label": spec["label"],
        "kind": "video" if video else "image",
        "label_long": catalog.label(model_id),
        "license": spec.get("license"),
        "notice": catalog.notice(model_id),
        "license_accepted": catalog.accepted(model_id),
        "ready_here": catalog.ready(model_id),
        "rank": spec.get("rank"),
        "steps": spec["steps"], "negative": bool(spec.get("negative")),
        "sizes": [{"width": s[0], "height": s[1]} for s in spec["sizes"]],
        "multiple": spec["multiple"], "side": list(spec["side"]),
        "max_pixels": spec["max_pixels"],
        "image_to_video": False,
    }
    if video:
        found.update({
            "fps": spec.get("fps", 16),
            "frames": {"base": spec["frame_base"], "step": spec["frame_step"],
                       "max": spec["max_frames"], "default": spec["default_frames"]},
            "durations": [{"frames": f, "seconds": s} for f, s in spec.get("durations") or []],
        })
    return found


def describe(kind: str | None = None) -> list:
    """Les modèles du catalogue (vidéo, image, ou tous), les plus puissants d'abord."""
    ids = [m for m in catalog.MODELS
           if kind is None or (catalog.is_video(m) == (kind == "video"))]
    ids.sort(key=lambda m: (catalog.MODELS[m].get("rank") or 99, m))
    return [describe_model(m) for m in ids]


# ------------------------------------------------------------------ la demande
def normalize(body: dict, *, app_id: str, where: list) -> dict:
    """La demande d'une appli, vérifiée : modèle connu, licence acceptée ici, réglages dans
    les bornes du modèle (images.normalize) → les paramètres du travail ; Invalid sinon."""
    model_id = str(body.get("model") or "")
    if model_id not in catalog.MODELS:
        raise Invalid("model_unavailable", t("gateway_native.unknown_model", model=model_id),
                      param="model", detail={"model": model_id})
    if not catalog.accepted(model_id):
        # La licence se lit et s'accepte dans AIODOS (au téléchargement) : l'appli la montre
        raise Invalid("license_required", t("gateway_native.license_required",
                                            name=catalog.label(model_id)),
                      param="model", status=403,
                      detail={"model": model_id, "license": catalog.model(model_id).get("license"),
                              "notice": catalog.notice(model_id)})
    if body.get("init_image") or body.get("image"):
        raise Invalid("invalid_request", t("gateway_native.no_start_image"), param="image")
    try:
        count = int(body.get("count") or 1)
    except (TypeError, ValueError) as exc:
        raise Invalid("invalid_request", t("imaging.bad_settings"), param="count") from exc
    if not 1 <= count <= MAX_COUNT:
        raise Invalid("invalid_request", t("gateway_native.count", max=MAX_COUNT),
                      param="count")
    asked = {k: body.get(k) for k in ("model", "prompt", "negative", "width", "height", "steps",
                                      "frames", "seed")}
    try:
        found = images.normalize({**asked, "count": count})
    except ValueError as exc:
        raise Invalid("invalid_request", str(exc)) from exc
    label = str(body.get("label") or "").strip()[:120] or None
    client_ref = str(body.get("client_ref") or "").strip()[:200] or None
    items = [{"label": label} for _ in range(count)]
    return {**found, "engine": ENGINE, "app_id": app_id, "where": list(where),
            "label": label, "client_ref": client_ref, "items": items,
            "priority": str(body.get("priority") or "normal")}


def split(params):
    """Une unité par image ou vidéo (graines qui se suivent), comme une création d'AIODOS."""
    keys = ("model", "prompt", "negative", "width", "height", "steps", "cfg", "batch", "frames")
    common = {k: params[k] for k in keys if k in params}
    units = [UnitSpec(TASK, "gpu", {**common, "seed": (params["seed"] + i) % images.SEED_SPACE,
                                    "index": i, "item": i})
             for i in range(params["count"])]
    title = params.get("label") or i18n.lazy(
        "imaging.job_videos" if catalog.is_video(params["model"]) else "imaging.job_images",
        prompt=images._short(params["prompt"]), n=params["count"])
    return title, units, {"batch": params["batch"]}


def expand(unit, here: bool = True, fresh: bool = True) -> dict:
    """Pour ce PC, l'ordre porte aussi « local » : l'appli, le travail et l'élément, qui ne
    partent jamais ailleurs (comme pour un travail ComfyUI)."""
    payload = unit["payload"] if isinstance(unit["payload"], dict) else json.loads(unit["payload"])
    if not here:
        return payload
    row = db.query_one("SELECT owner_app FROM jobs WHERE id=?", (unit["job_id"],))
    return {**payload, "local": {"app_id": row["owner_app"] if row else None,
                                 "job_id": unit["job_id"], "unit_id": unit["id"],
                                 "item": payload.get("item", payload.get("index", 0))}}


def compute(payload, file, options, stop=None):
    """Le calcul d'une création d'AIODOS (images.compute_image), sans « local ». Sur ce PC,
    chaque pas de sd-server va dans l'unité (units.progress : la passerelle en tire le
    pourcentage de l'appli) et dans la vue Images et la vue Tâches (jobs/live.py)."""
    clean = {k: v for k, v in payload.items() if k != "local"}
    local = payload.get("local") or {}
    on_step = None
    if local.get("unit_id"):
        from aiodos.jobs import live

        def on_step(step):
            live.step(local["unit_id"], local.get("job_id"), step)
    return images.compute_image(clean, file, options, stop, on_step=on_step)


def validate(payload, output):
    images.check_image({k: v for k, v in payload.items() if k != "local"}, output)


def assimilate(payload, output) -> dict:
    """Le PNG ou le WebM, contrôlé, rangé pour l'appli (gateway/file_store.py)."""
    from aiodos.gateway import file_store
    local = payload.get("local") or {}
    clean = {k: v for k, v in payload.items() if k != "local"}
    data = images._decoded(clean, output)
    video = catalog.is_video(clean["model"])
    job = db.query_one("SELECT public_id FROM jobs WHERE id=?", (local["job_id"],))
    folder = paths.engine_runs_dir() / ("native-" + secrets.token_hex(6))
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{clean['model']}-{int(clean['seed'])}.{'webm' if video else 'png'}"
    path.write_bytes(data)
    machine = str(output.get("machine") or "")[:80] or None
    this = str(settings.get("node_name") or settings.machine_name())[:80]
    place = "here" if machine in (None, this) else "mine"
    row = file_store.add(local["app_id"], local["job_id"], job["public_id"],
                         int(local.get("item", 0)), path, node=ENGINE,
                         kind="video/webm" if video else "image/png", size=len(data),
                         sha256=hashlib.sha256(data).hexdigest(), machine=machine, place=place,
                         engine=f"aiodos:{clean['model']}")
    try:
        folder.rmdir()
    except OSError:
        pass
    return {"files": [row["id"]], "machine": machine, "place": place,
            "seconds": output.get("seconds"), "engine": f"aiodos:{clean['model']}",
            "seed": int(clean["seed"])}


def finalize(job_id, params, units) -> dict:
    done = [u for u in units if u["status"] == "done"]
    return {"files": sum(len((u["result"] or {}).get("files") or []) for u in done),
            "units_done": len(done)}


register_portable(TASK, compute, assimilate, requires=images.requires_image, validate=validate,
                  here=images.runnable_here, mine_only=True, expand=expand)
register_job_kind(KIND, split, finalize)
