with open("scripts/domeggook_dump.html", "rb") as f:
    import gzip
    data = f.read()
    try:
        data = gzip.decompress(data)
    except:
        pass
    text = data.decode("euc-kr", errors="replace")

import re

# Look for '선결제' or '배송비'
for line in text.splitlines():
    if "배송" in line or "deli" in line.lower():
        clean = re.sub(r'<[^>]+>', ' ', line).strip()
        if clean and len(clean) < 150:
            print("DELI LINE:", clean)
