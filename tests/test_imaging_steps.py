"""Les pas de sd-server lus dans son journal (imaging/steps.py) : la barre écrite par
sd-server (« 17/20 - 92.25s/it - ETA 04:18 », extrait réel du 04/12/2026, Wan 2.2 TI2V 5B
en 1280 × 704), jamais celles du chargement des poids (« 27/27 - 727.63MB/s ») ; seulement
ce qui suit la position relevée au début du calcul, et tout le journal s'il est neuf."""
from aiodos.imaging import steps
from aiodos.jobs import queue

LOADING = (b"  |##################################################| 27/27 - 727.63MB/s\x1b[K\n"
           b"[I] loading tensors completed, taking 0.23s --- model_loader.cpp:1427\n")
BEFORE = b"[I] generate_video 1280x704x121 --- video.cpp:1679\n"
BAR = (b"  |==>        |  1/20 -  93.38s/it - ETA 29:34\x1b[K"
       b"  |=====>     |  2/20 -  84.45s/it - ETA 26:40\x1b[K"
       b"  |=========> | 17/20 -  92.25s/it - ETA 04:18\x1b[K")


def test_the_last_step_after_the_mark(tmp_path):
    log = tmp_path / "sd-server.log"
    log.write_bytes(b"  |#####| 20/20 - 80.00s/it - ETA 00:00\x1b[K\n" + LOADING)
    mark = steps.size(log)
    assert steps.read(mark, log) is None                 # chargement : pas encore de pas
    log.write_bytes(log.read_bytes() + BEFORE + BAR)
    now = steps.read(mark, log)
    assert now["step"] == 17 and now["steps"] == 20 and now["phase"] == "sampling"
    assert now["eta_s"] == 4 * 60 + 18 and now["s_per_step"] == 92.25
    assert abs(now["fraction"] - steps.SAMPLING_SHARE * 17 / 20) < 1e-3


def test_last_step_is_decoding_and_fast_images_in_it_per_s(tmp_path):
    log = tmp_path / "sd-server.log"
    log.write_bytes(BAR + b"  |##########| 20/20 -  85.10s/it\x1b[K\n")
    now = steps.read(0, log)
    assert now["phase"] == "decoding" and now["fraction"] == steps.DECODING_SHARE
    log.write_bytes(b"  |###   | 3/8 - 2.50it/s\x1b[K")
    now = steps.read(0, log)
    assert now["step"] == 3 and now["s_per_step"] == 0.4 and now["eta_s"] is None


def test_a_new_log_is_read_from_its_start(tmp_path):
    log = tmp_path / "sd-server.log"
    log.write_bytes(LOADING * 50)
    mark = steps.size(log)
    log.write_bytes(BAR)                                  # sd-server relancé : journal neuf
    assert steps.read(mark, log)["step"] == 17
    assert steps.read(0, tmp_path / "absent.log") is None


def test_unit_steps_only_from_a_full_progress():
    assert queue.unit_steps(None) is None
    assert queue.unit_steps('{"stage": "running", "at": 1}') is None
    assert queue.unit_steps("pas du json") is None
    found = queue.unit_steps('{"stage": "running", "step": 2, "steps": 20, "fraction": 0.085,'
                             ' "eta_s": 1600, "phase": "sampling", "s_per_step": 84.45}')
    assert found == {"step": 2, "steps": 20, "s_per_step": 84.45, "eta_s": 1600,
                     "phase": "sampling", "fraction": 0.085}
