"""Le moteur d'AIODOS ouvert aux applications (droit engines:native, gateway/native_jobs.py,
jobs/kinds/app_images.py) : une appli décrit ses modèles, dépose une vidéo Wan, la suit et en
récupère le fichier comme ceux d'un travail ComfyUI ; une licence non acceptée est refusée
avec son texte ; sans le droit, rien. Le calcul (sd-server) est simulé : generate.video rend
un WebM factice, le modèle est « prêt »."""
import hashlib
import time

import pytest
from fastapi.testclient import TestClient

from aiodos import settings
from aiodos.api.server import create_app
from aiodos.gateway import access_flow, caller
from aiodos.imaging import catalog, generate
from aiodos.imaging import engine as images_engine
from aiodos.knowledge import store
from tests.nodes import free_port
from tests.ollama_stub import OllamaStub
from tests.test_gateway_apps import ME, REQUEST, SHOW, TOKEN, Node

NATIVE = {**REQUEST, "client_id": "arkane.pandora", "scope": "chat engines:native"}
COMFY_ONLY = {**REQUEST, "client_id": "arkane.pandora", "scope": "chat engines:comfyui"}
WAN = "wan2.1-t2v-1.3b"                 # Apache-2.0 : sans licence à accepter
H3 = "minimax-h3"                       # licence restrictive
FAKE_WEBM = generate.WEBM_SIGNATURE + b"\x00" * 8 + b"webm" + b"\x00" * 200


@pytest.fixture
def node(tmp_path, monkeypatch):
    monkeypatch.setattr(caller, "of_pid", lambda pid: ME)
    monkeypatch.setattr(caller, "identify", lambda scope: ME)
    monkeypatch.setattr(images_engine, "folder", lambda: tmp_path / "sdcpp")
    monkeypatch.setattr(catalog, "ready", lambda model_id: model_id in catalog.MODELS)
    made = []
    hold = {}                               # « step » : un pas annoncé, puis attendre « go »

    def video(payload, halt=None, on_step=None):
        made.append(dict(payload))
        if hold and on_step is not None:
            on_step(hold["step"])
            hold["go"].wait(10)
        return {"webm": FAKE_WEBM, "frames": payload["frames"], "fps": 16, "seconds": 0.2}

    monkeypatch.setattr(generate, "video", video)
    with OllamaStub(["petit:1b"]) as ollama:
        port = free_port()
        settings.set_many({"ollama_url": ollama.url, "gateway_port": port,
                           "llm_engine": "ollama"})
        store.ensure_defaults()
        with TestClient(create_app(TOKEN, {"testserver"}, show_key=SHOW)) as ui:
            access_flow._hooks["approval_ui"] = True
            found = Node(ui, port, ollama)
            found.made = made
            found.hold = hold
            yield found


def wait_for(node, key, job_id, timeout=20):
    deadline = time.time() + timeout
    while time.time() < deadline:
        job = node.call("GET", f"/aiodos/v1/jobs/{job_id}", key=key).json()
        if job["status"] in ("completed", "failed", "cancelled"):
            return job
        time.sleep(0.1)
    raise AssertionError(f"travail encore {job['status']}")


def test_an_app_lists_aiodos_models_and_makes_a_wan_video(node):
    key = node.connect(NATIVE)
    info = node.call("GET", "/aiodos/v1/info", key=key).json()
    assert "engines.native" in info["features"]
    [native] = node.call("GET", "/aiodos/v1/engines", key=key).json()["engines"]
    assert native["id"] == "native" and native["here"]["enabled"] is True
    models = {m["id"]: m for m in native["models"]}
    assert {WAN, H3, "wan2.2-ti2v-5b"} <= set(models)
    wan = models[WAN]
    assert wan["kind"] == "video" and wan["license_accepted"] and wan["ready_here"]
    assert wan["frames"]["default"] and wan["sizes"] and wan["image_to_video"] is False
    assert models[H3]["license_accepted"] is False and models[H3]["notice"]
    body = {"engine": "native", "model": WAN, "prompt": "Un phare sous la brume",
            "frames": wan["frames"]["default"], "seed": 41, "count": 2,
            "label": "Plan 3", "client_ref": "pandora:wan:p3"}
    reply = node.call("POST", "/aiodos/v1/jobs", key=key, json=body)
    assert reply.status_code == 202, reply.text
    job = reply.json()
    assert job["engine"] == "native" and job["label"] == "Plan 3"
    again = node.call("POST", "/aiodos/v1/jobs", key=key, json=body)       # même client_ref
    assert again.status_code == 200 and again.json()["id"] == job["id"]
    done = wait_for(node, key, job["id"])
    assert done["status"] == "completed", done
    assert sorted(p["seed"] for p in node.made) == [41, 42]                 # graines suivies
    files = node.call("GET", f"/aiodos/v1/jobs/{job['id']}/files", key=key).json()["files"]
    assert len(files) == 2 and all(f["type"] == "video/webm" for f in files)
    whole = node.call("GET", f"/aiodos/v1/files/{files[0]['id']}/content", key=key)
    assert whole.status_code == 200 and whole.content == FAKE_WEBM
    assert hashlib.sha256(whole.content).hexdigest() == files[0]["sha256"]
    # Rien n'entre dans la galerie d'AIODOS : ce sont les fichiers de l'appli
    assert node.ui.get("/api/images", headers={"X-Aiodos-Token": TOKEN}).json() == []


def test_a_restricted_licence_must_be_accepted_in_aiodos(node):
    key = node.connect(NATIVE)
    body = {"engine": "native", "model": H3, "prompt": "Un renard dans la neige"}
    reply = node.call("POST", "/aiodos/v1/jobs", key=key, json=body)
    assert reply.status_code == 403, reply.text
    error = reply.json()["error"]
    assert error["code"] == "license_required"
    detail = error["aiodos"]["detail"]
    assert detail["notice"] and detail["model"] == H3
    settings.set_many({"licenses_accepted": [H3]})
    assert node.call("POST", "/aiodos/v1/jobs", key=key, json=body).status_code == 202


def test_bad_requests_and_rights(node):
    key = node.connect(NATIVE)
    bad = node.call("POST", "/aiodos/v1/jobs", key=key,
                    json={"engine": "native", "model": "inconnu", "prompt": "x"})
    assert bad.status_code == 400 and bad.json()["error"]["code"] == "model_unavailable"
    start = node.call("POST", "/aiodos/v1/jobs", key=key,
                      json={"engine": "native", "model": WAN, "prompt": "x", "image": "a.png"})
    assert start.status_code == 400
    many = node.call("POST", "/aiodos/v1/jobs", key=key,
                     json={"engine": "native", "model": WAN, "prompt": "x", "count": 99})
    assert many.status_code == 400
    # Le droit natif seul n'ouvre ni les entrées @in: ni le pré-vol ComfyUI, ni ses travaux
    sha = "0" * 64
    assert node.call("HEAD", f"/aiodos/v1/inputs/{sha}", key=key).status_code == 403
    plan = node.call("POST", "/aiodos/v1/engines/comfyui/plan", key=key, json={"graph": {}})
    assert plan.status_code == 403
    comfy = node.call("POST", "/aiodos/v1/jobs", key=key, json={"graph": {}})
    assert comfy.status_code == 403
    assert comfy.json()["error"]["aiodos"]["detail"]["scope"] == "engines:comfyui"
    # Le droit ComfyUI seul ne donne pas le moteur d'AIODOS
    other = node.connect(COMFY_ONLY)
    refused = node.call("POST", "/aiodos/v1/jobs", key=other,
                        json={"engine": "native", "model": WAN, "prompt": "x"})
    assert refused.status_code == 403
    assert refused.json()["error"]["aiodos"]["detail"]["scope"] == "engines:native"
    engines = node.call("GET", "/aiodos/v1/engines", key=other).json()["engines"]
    assert [e["id"] for e in engines] == ["comfyui"]


def test_a_long_video_tells_its_steps_to_the_app(node):
    """Constat du 04/12/2026 : une vidéo Wan de 35 min restait à 0 % chez l'appli. Les pas de
    sd-server (imaging/steps.py) passent par l'unité : pourcentage, temps restant, phrase."""
    import threading
    key = node.connect(NATIVE)
    node.hold.update(step={"step": 17, "steps": 20, "s_per_step": 92.25, "eta_s": 258,
                           "phase": "sampling", "fraction": 0.7225},
                     go=threading.Event())
    body = {"engine": "native", "model": WAN, "prompt": "Un phare sous la brume",
            "frames": 17, "seed": 3, "label": "Plan long"}
    job = node.call("POST", "/aiodos/v1/jobs", key=key, json=body).json()
    try:
        deadline, seen = time.time() + 20, None
        while time.time() < deadline:
            seen = node.call("GET", f"/aiodos/v1/jobs/{job['id']}", key=key).json()
            if seen["progress"]["percent"]:
                break
            time.sleep(0.1)
        progress = seen["progress"]
        assert progress["percent"] == 72 and progress["eta_s"] == 258, progress
        assert "17" in progress["message"] and "20" in progress["message"]
        assert seen["units"][0]["steps"]["step"] == 17
        # La vue Tâches d'AIODOS : la part faite dans le résumé du travail
        listed = node.ui.get("/api/jobs", headers={"X-Aiodos-Token": TOKEN}).json()
        mine = [j for j in (listed.get("jobs") if isinstance(listed, dict) else listed)
                if j.get("live")]
        assert mine and mine[0]["live"]["fraction"] == 0.7225
    finally:
        node.hold["go"].set()
    done = wait_for(node, key, job["id"])
    assert done["status"] == "completed" and done["progress"]["percent"] == 100
    assert done["progress"]["eta_s"] is None
