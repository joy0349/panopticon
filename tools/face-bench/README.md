# Face recogniser swap (Immich)

Panopticon's face matching (`api/faces.py`, `FACE_MODEL`, the distance thresholds) assumes the stored Immich
face embeddings come from one specific recogniser: AdaFace ViT-B KP-RPE (WebFace12M), installed in Immich's
`antelopev2` slot. These scripts put it there. They run **on the Immich host, as root**, and change Immich's
database, so read them first and take a backup. The thresholds were measured on the author's own labelled
faces; check them on yours (the benchmark scripts are not included).

`crops.npz`, the CSV files and anything in `/root/face-swap` are biometric data: delete them when done.

Order:
1. `setup-convert.sh`: throwaway CPU environment in `/opt/face-convert`; downloads the model, converts it to
   ONNX with `convert.py` (as `nobody`; **review the downloaded model code first**) and checks it with `check.py`.
2. Back up Immich's database, settings and `.env` (`rollback.sh` expects them in `/root/immich-bak/<name>`).
3. `install.sh`: puts the ONNX file in the `antelopev2` slot and restarts the ML service.
4. `export.sql` (one row per face, no names) gives the face list; `crops.py` re-detects and aligns each face
   with Immich's own geometry; `embed.py` computes the new embeddings (`new.csv`); `mltest.py` compares them with
   what the running ML service returns for the same image.
5. Stop `immich-web`, run `apply.sql` (reads `/tmp/face-swap/new.csv`; replaces embeddings in place, faces and
   people are untouched), `reindex index face_index`, start `immich-web`.

Undo with `rollback.sh` (`DB=<copy>` rehearses it on a copy). Only embeddings are restored; faces added after
the swap need face detection run again.
