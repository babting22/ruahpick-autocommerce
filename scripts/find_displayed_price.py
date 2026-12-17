with open("scripts/domeggook_dump.html", "rb") as f:
    import gzip
    data = f.read()
    try:
        data = gzip.decompress(data)
    except:
        pass
    text = data.decode("euc-kr", errors="replace")

import re

# Find buyer price / display price
for m in re.finditer(r'<td[^>]*id="[^"]*price[^"]*"[^>]*>(.*?)</td>', text, re.I):
    print("ID PRICE:", m.group(0))

for m in re.finditer(r'<b[^>]*class="[^"]*price[^"]*"[^>]*>(.*?)</b>', text, re.I):
    print("B PRICE:", m.group(0))

for m in re.finditer(r'<strong>([\d,]+)</strong>\s*원', text):
    print("STRONG WON:", m.group(0))
