with open("scripts/domeggook_dump.html", "rb") as f:
    import gzip
    data = f.read()
    try:
        data = gzip.decompress(data)
    except:
        pass
    text = data.decode("euc-kr", errors="replace")

import re

# Search around "15,150" or "15150"
for m in re.finditer(r'.{0,60}15150.{0,60}', text):
    print("MATCH 15150:", m.group(0))

# Search for the actual table of prices
table = re.findall(r'<table[^>]*class="[^"]*(?:unitPrice|price|lOpt)[^"]*"[^>]*>(.*?)</table>', text, re.I | re.S)
for t in table[:3]:
    clean = re.sub(r'<[^>]+>', ' ', t)
    print("TABLE:", " ".join(clean.split()))

# Find all price rows in the page
rows = re.findall(r'<tr[^>]*>(.*?)</tr>', text, re.I | re.S)
for r in rows:
    if "개" in r and "원" in r and any(d in r for d in "0123456789"):
        clean = re.sub(r'<[^>]+>', ' ', r)
        print("ROW:", " ".join(clean.split()))
