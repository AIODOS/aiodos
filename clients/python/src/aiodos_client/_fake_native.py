# SPDX-License-Identifier: Apache-2.0
# aiodos-client 0.2.0
"""Le moteur d'AIODOS lui-même dans le faux AIODOS (droit « engines:native » ; vrai côté :
gateway/native_jobs.py et jobs/kinds/app_images.py du dépôt d'AIODOS).

Deux modèles : Wan 2.1 T2V 1,3B (Apache-2.0, prêt) et MiniMax H3 (licence restrictive, non
acceptée tant que `accept_license("minimax-h3")` n'a pas été appelé). Une vidéo faite est un
petit WebM factice ; le travail se suit comme un travail ComfyUI (mêmes routes, mêmes
commandes)."""

import hashlib
import time

from . import _fake_jobs as _fj

NATIVE_SCOPE = "engines:native"
NATIVE_FEATURE = "engines.native"
NATIVE_FIELDS = {"engine", "model", "prompt", "negative", "width", "height", "steps", "frames",
                 "seed", "count", "label", "client_ref", "priority", "where"}
MAX_NATIVE_COUNT = 8
WEBM = b"\x1a\x45\xdf\xa3" + b"\x00" * 8 + b"webm" + b"\x00" * 64
NATIVE_MODELS = (
    {"id": "wan2.1-t2v-1.3b", "name": "wan2.1-t2v-1.3b", "label": "Wan 2.1 T2V 1.3B",
     "kind": "video", "license": "Apache-2.0", "notice": None, "restricted": False,
     "ready_here": True, "steps": 20, "negative": True, "fps": 16,
     "sizes": [{"width": 832, "height": 480}, {"width": 480, "height": 832}],
     "multiple": 16, "side": [256, 1280], "max_pixels": 832 * 480,
     "frames": {"base": 1, "step": 4, "max": 161, "default": 33},
     "durations": [{"frames": 33, "seconds": 2}, {"frames": 81, "seconds": 5}],
     "image_to_video": False},
    {"id": "minimax-h3", "name": "minimax-h3", "label": "MiniMax H3", "kind": "video",
     "license": "MiniMax H3 Community License", "restricted": True,
     "notice": "Licence MiniMax H3 : son usage est exclu dans l'Union européenne (factice).",
     "ready_here": True, "steps": 20, "negative": False, "fps": 24,
     "sizes": [{"width": 864, "height": 480}, {"width": 480, "height": 864}],
     "multiple": 32, "side": [256, 1344], "max_pixels": 1344 * 768,
     "frames": {"base": 5, "step": 17, "max": 260, "default": 56},
     "durations": [{"frames": 56, "seconds": 2.3}], "image_to_video": False},
)


class FakeNative:
    """Mixin de FakeJobs : le moteur « native »."""

    def _init_native(self):
        self.licenses_accepted = set()
        self.native_ready = True              # faux : stable-diffusion.cpp installé ici

    def accept_license(self, model_id):
        """Comme accepter la licence dans AIODOS (Images et vidéos → Modèles)."""
        self.licenses_accepted.add(str(model_id))

    def _native_models(self):
        out = []
        for spec in NATIVE_MODELS:
            m = {k: v for k, v in spec.items() if k != "restricted"}
            m["license_accepted"] = (not spec["restricted"]) or spec["id"] in self.licenses_accepted
            out.append(m)
        return out

    def _native_engine(self, where):
        here = "here" in where
        return {"id": "native", "label": "AIODOS",
                "here": {"enabled": self.native_ready} if here else None,
                "machines": {"here": 1 if here and self.native_ready else 0, "mine": None,
                             "friends": None, "public": None},
                "models": self._native_models(), "object_info": None, "recipes": 0}

    def _native_check(self, body):
        unknown = sorted(set(body) - NATIVE_FIELDS)
        if unknown:
            raise _fj._Refused("invalid_request", f"Champ inconnu : « {unknown[0]} ».",
                           param=unknown[0])
        spec = next((m for m in NATIVE_MODELS if m["id"] == body.get("model")), None)
        if spec is None:
            raise _fj._Refused("model_unavailable", f"Modèle inconnu d'AIODOS : "
                           f"« {body.get('model')} ».", param="model", status=400,
                           model=body.get("model"))
        if spec["restricted"] and spec["id"] not in self.licenses_accepted:
            raise _fj._Refused("license_required", f"La licence de {spec['label']} n'est pas "
                           "encore acceptée dans AIODOS.", status=403, param="model",
                           model=spec["id"], license=spec["license"], notice=spec["notice"])
        prompt = str(body.get("prompt") or "").strip()
        if not prompt:
            raise _fj._Refused("invalid_request", "Décris la vidéo.", param="prompt")
        try:
            count = int(body.get("count") or 1)
            frames = int(body.get("frames") or spec["frames"]["default"])
        except (TypeError, ValueError):
            raise _fj._Refused("invalid_request", "Réglages invalides.") from None
        if not 1 <= count <= MAX_NATIVE_COUNT:
            raise _fj._Refused("invalid_request", f"Entre 1 et {MAX_NATIVE_COUNT} vidéos par "
                           "travail.", param="count")
        rule = spec["frames"]
        if not rule["base"] <= frames <= rule["max"] or (frames - rule["base"]) % rule["step"]:
            raise _fj._Refused("invalid_request", "Nombre d'images non permis par ce modèle.",
                           param="frames")
        seed = body.get("seed")
        seed = int(seed) if seed not in (None, "") else 1234
        return spec, count, seed

    def _native_submit(self, h, record, body):
        app = record["id"]
        ref = body.get("client_ref") or h.headers.get("Idempotency-Key")
        with self._lock:
            old = next((j for j in self._jobs.values()
                        if ref and j["app"] == app and j["client_ref"] == ref), None)
            if old is not None:
                self._tick(old)
                return self._send_json(h, 200, self._public(old))
        where = self._where(h, record, {"where": body.get("where")})
        spec, count, seed = self._native_check(body)
        with self._lock:
            active = [j for j in self._jobs.values()
                      if j["app"] == app and _fj._status(j) not in _fj.FINISHED]
            if len(active) >= _fj.MAX_ACTIVE:
                raise _fj._Refused("quota_exceeded", f"{_fj.MAX_ACTIVE} travaux actifs au plus par "
                               "application.", quota="active_jobs", max=_fj.MAX_ACTIVE)
        now = time.monotonic()
        job = {"id": _fj._b64id("job_", 12), "app": app, "label": body.get("label"),
               "client_ref": ref, "priority": body.get("priority", "normal"),
               "where": where, "runner": {"name": "CE-PC", "place": "here"},
               "graphs": [], "engine": "native", "native_model": spec["id"],
               "created": int(time.time()), "started": None, "finished": None, "clock": now,
               "paused": False, "pause_mode": None, "cancelled": False, "cancelled_by": None,
               "cancel_at": None, "failures": {}, "units": []}
        for index in range(count):
            job["units"].append({"index": index, "label": body.get("label"), "graph": 0,
                                 "seed": seed + index, "status": "queued", "t0": None,
                                 "files": [], "seconds": None, "error": None})
        with self._lock:
            for index, code, message in self._next_failures:
                job["failures"][index] = (code, message)
            self._next_failures.clear()
            self._seq += 1
            job["seq"] = self._seq
            self._jobs[job["id"]] = job
            self.last_job_id = job["id"]
            public = self._public(job)
        return self._send_json(h, 202, public,
                               headers={"Location": f"/aiodos/v1/jobs/{job['id']}"})

    def _native_output(self, job, unit):
        data = WEBM + f"{job['id']}:{unit['index']}:{unit['seed']}".encode("utf-8")
        file_id = _fj._b64id("file_", 16)
        self._files[file_id] = {"id": file_id, "job": job["id"], "app": job["app"],
                                "unit": unit["index"], "node": "native", "type": "video/webm",
                                "data": data, "sha256": hashlib.sha256(data).hexdigest(),
                                "machine": job["runner"]["name"],
                                "place": job["runner"]["place"],
                                "created": int(time.time()), "served": 0, "fetched_at": None}
        return file_id
