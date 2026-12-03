# SPDX-License-Identifier: Apache-2.0
# aiodos-client 0.2.0
"""`ai.native` : les images et vidéos du moteur d'AIODOS lui-même (Wan 2.1 et 2.2, MiniMax H3,
FLUX…), droit « engines:native » (docs/api-applications.md § 5.8).

- `models(kind)` : les modèles d'AIODOS (« video », « image » ou tous), avec de quoi construire
  une demande (tailles, images par seconde, nombres d'images permis, pas), leur licence, si
  elle est acceptée dans AIODOS, et s'ils sont prêts sur ce PC ;
- `submit(...)` : dépose une demande → Job (suivi, fichiers : comme un travail ComfyUI) ;
- `run(...)` : submit, wait, download → les chemins des fichiers (WebM pour une vidéo, PNG
  pour une image).

Une licence restrictive (MiniMax H3…) se lit et s'accepte dans AIODOS : tant qu'elle ne l'est
pas, submit lève AiodosError « license_required », avec le texte dans `detail["notice"]`, que
l'appli montre. Tant que `features` n'annonce pas « engines.native », tout lève NotSupported
sans rien essayer.
"""

import logging
import tempfile

from . import errors, texts
from .access import normalize_where
from .comfy import _failure
from .jobs import FEATURE as JOBS
from .jobs import Job

log = logging.getLogger("aiodos_client")

FEATURE = "engines.native"
ENGINE = "native"
KINDS = ("video", "image")


class Native:
    """Le moteur d'AIODOS par la passerelle : `ai.native`."""

    def __init__(self, client):
        self._client = client

    def models(self, kind=None) -> list:
        """Les modèles d'AIODOS (dicts tels qu'AIODOS les décrit : id, label, kind, sizes,
        fps, frames, durations, steps, license, notice, license_accepted, ready_here)."""
        if kind is not None and kind not in KINDS:
            raise ValueError("kind : « video », « image » ou None")
        client = self._client
        data = client._call("GET", "/aiodos/v1/engines", feature=FEATURE)
        entries = data.get("engines") if isinstance(data, dict) else None
        if not isinstance(entries, list):
            raise errors.make("protocol", client.lang)
        found = next((e for e in entries if isinstance(e, dict) and e.get("id") == ENGINE), None)
        models = [m for m in (found or {}).get("models") or () if isinstance(m, dict)
                  and isinstance(m.get("id"), str)]
        return [m for m in models if kind is None or m.get("kind") == kind]

    def submit(self, model, prompt, *, frames=None, width=None, height=None, seed=None,
               count=1, negative=None, steps=None, where=None, priority="normal", label=None,
               client_ref=None, cancel=None):
        """Dépose une demande au moteur d'AIODOS et rend son Job (« queued »). `frames` : le
        nombre d'images d'une vidéo (celui du modèle par défaut) ; `where` resserre le lieu
        (« here », « mine ») ; le même `client_ref` rend le même travail."""
        client = self._client
        client._gate(FEATURE, JOBS)
        body = {"engine": ENGINE, "model": str(model), "prompt": str(prompt),
                "count": int(count), "priority": priority}
        for key, value in (("frames", frames), ("width", width), ("height", height),
                           ("seed", seed), ("negative", negative), ("steps", steps),
                           ("label", label), ("client_ref", client_ref)):
            if value is not None:
                body[key] = value
        circles = normalize_where(where)
        headers = {"X-Aiodos-Where": ",".join(circles)} if circles else {}
        data = client._call("POST", "/aiodos/v1/jobs", body=body, feature=(FEATURE, JOBS),
                            headers=headers, cancel=cancel)
        if not isinstance(data, dict) or not isinstance(data.get("id"), str) or not data["id"]:
            raise errors.make("protocol", client.lang)
        job = Job(client, data["id"], data)
        log.info("Travail du moteur d'AIODOS %s déposé (%s, %d unités).", job.id, model,
                 job.progress.total)
        return job

    def run(self, model, prompt, *, dest_dir=None, stem=None, timeout=None, on_file=None,
            cancel=None, **options):
        """submit(), wait(), download() : rend les chemins des fichiers (Downloads). Lève
        EngineFailed si rien n'a abouti, Cancelled si le travail a été annulé, Timeout au-delà
        de `timeout` secondes."""
        job = self.submit(model, prompt, cancel=cancel, **options)
        job.wait(timeout=timeout, cancel=cancel)
        lang = self._client.lang
        if job.status == "cancelled":
            raise errors.make("cancelled", lang, message=texts.error("job_cancelled", lang),
                              hint=texts.hint("job_cancelled", lang),
                              detail={"job": job.id, "by": job.cancelled_by})
        if job.status == "failed":
            raise _failure(job, lang)
        folder = dest_dir if dest_dir is not None else tempfile.mkdtemp(prefix="aiodos-")
        return job.download(folder, stem=stem, on_file=on_file, cancel=cancel)
