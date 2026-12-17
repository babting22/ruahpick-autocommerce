with open("scripts/domeggook_dump.html", "rb") as f:
    import gzip
    data = f.read()
    try:
        data = gzip.decompress(data)
    except:
        pass
    text = data.decode("euc-kr", errors="replace")

import re

for val in ["26600", "28100", "15150"]:
    for m in re.finditer(rf'.{{0,40}}{val}.{{0,40}}', text):
        clean = " ".join(m.group(0).split())
        print(f"[{val}]:", clean)
