"""Ask the running ML service for faces with the new model and compare with the offline result.

usage: mltest.py preview.jpg new.csv faces_of_that_image(comma separated ids)
"""
import csv
import json
import sys
import urllib.request
import uuid

import numpy as np

path, table, ids = sys.argv[1], sys.argv[2], sys.argv[3].split(",")
entries = {"facial-recognition": {"detection": {"modelName": "antelopev2", "options": {"minScore": 0.7}},
                                  "recognition": {"modelName": "antelopev2"}}}
edge = uuid.uuid4().hex
body = (f'--{edge}\r\nContent-Disposition: form-data; name="entries"\r\n\r\n{json.dumps(entries)}\r\n'
        f'--{edge}\r\nContent-Disposition: form-data; name="image"; filename="a.jpg"\r\n'
        "Content-Type: image/jpeg\r\n\r\n").encode() + open(path, "rb").read() + f"\r\n--{edge}--\r\n".encode()
request = urllib.request.Request("http://127.0.0.1:3003/predict", body,
                                 {"Content-Type": f"multipart/form-data; boundary={edge}"})
faces = json.load(urllib.request.urlopen(request, timeout=300))["facial-recognition"]
offline = {r[0]: np.array(json.loads(r[1])) for r in csv.reader(open(table)) if r[0] in ids}
unit = lambda v: v / np.linalg.norm(v)
best = [max(float(unit(np.array(json.loads(f["embedding"]))) @ unit(o)) for f in faces) for o in offline.values()]
print(f"service found {len(faces)} faces; best match for each stored face: {[round(b, 4) for b in best]}")
sys.exit(0 if best and min(best) > 0.999 else 1)
