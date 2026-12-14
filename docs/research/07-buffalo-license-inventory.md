# Buffalo-L model license inventory — 2026-12-14

Location: `/media/seagatefatgreenNADD046Gunified/unifiedanalyzer/media_derived/faces/models/`

| File | Role (InsightFace buffalo_l pack) |
|---|---|
| `buffalo_l/det_10g.onnx` | detection |
| `buffalo_l/w600k_r50.onnx` | recognition embedding (512-d, matches faiss_index dimension) |
| `buffalo_l/1k3d68.onnx` | 3D landmarks |
| `buffalo_l/2d106det.onnx` | 2D landmarks |
| `buffalo_l/genderage.onnx` | gender/age attributes |
| `buffalo_l.zip` | original downloaded pack archive |

License files on disk: **none** — no `LICENSE`/`LICENCE`/`MODEL.LICENSE`
files anywhere under `media_derived/faces/` (verified by find, 2026-12-14).
Also present: `gan/deepfake_detector.onnx` (+ sha256 sidecar), and the
analyzer `models/` YuNet (`face_detection_yunet_2023mar.onnx`) and SFace
(`face_recognition_sface_2021dec.onnx`) OpenCV models.

## Terms (upstream, verified 2026-12-13)

InsightFace `server/LICENSING.md`: code/SDK MIT; **open-source model
packages are licensed for non-commercial academic research only**;
commercial use requires InsightFace licensing. Model directories are
supposed to carry a `MODEL.LICENSE` file — absent here (see above).

## Decision recorded

2026-12-14 Bryan accepted this deployment's use on a **non-commercial /
personal basis**. The runtime gate (`src/face/snapshot.py::check_model_license`,
wired into `src/face_worker.py::_get_cached_face_detector` and snapshot
publishing) is fail-closed for any model not on the approved list, and
buffalo_l's approval basis is this acceptance. The gate must be revisited
if use becomes commercial, weights are redistributed/shared, or new
unapproved models are introduced.

## API_TOKEN blocker (not enforced yet, deliberately)

`src/face/api/auth.py::require_token` is wired into all `/api/face` mounts
(SPEC-09), but `api_token` is empty, so auth is a no-op. Setting `API_TOKEN`
today would break the dashboard: `frontend/src` contains **no**
Authorization/Bearer handling (verified by grep 2026-12-14), so every Faces
page call would 401. Enforcement requires, in order: (1) token plumbing in
the frontend API client, (2) a frontend dist rebuild, (3) setting
`API_TOKEN` in `.env` and restarting analyzer/face_worker. Queued as a
follow-up; until then the face API relies on the deployment being
single-user/local (analyzer binds 0.0.0.0:8002 on the host network — treat
host access as trusted).
