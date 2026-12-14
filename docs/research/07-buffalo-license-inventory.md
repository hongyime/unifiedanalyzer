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

## API_TOKEN enforcement (wired 2026-12-14)

`API_TOKEN` is set in the root `.env` (gitignored) and the same value in
`frontend/.env.local` as `VITE_FACE_API_TOKEN` (also gitignored). The
frontend fetch helpers in `frontend/src/api.ts` send
`Authorization: Bearer <token>` on `/face*` paths only; the dist was
rebuilt with the token baked in (single-user local deployment — anyone
with dashboard access can read the bundle token; acceptable here, noted
deliberately). `require_token` on all `/api/face` mounts now returns 401
without the header. Verified live after analyzer recreate: no-token → 401,
with-token → 200 on `/api/face/stats`. Clearing `API_TOKEN` reverts to the
previous no-op behavior.
