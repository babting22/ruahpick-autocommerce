with open("scripts/domeggook_dump.html", "rb") as f:
    import gzip
    data = f.read()
    try:
        data = gzip.decompress(data)
    except:
        pass
    text = data.decode("euc-kr", errors="replace")

import re

# Search around "판매단가"
idx = text.find("판매단가")
while idx != -1:
    snippet = text[idx:idx+500]
    # Clean tags
    clean = re.sub(r'<[^>]+>', ' ', snippet).strip()
    print("--- SNIPPET ---")
    print(" ".join(clean.split()))
    idx = text.find("판매단가", idx+500)

# Check DOM elements with numbers
for m in re.finditer(r'<td[^>]*class="[^"]*price[^"]*"[^>]*>(.*?)</td>', text, re.I):
    print("TD PRICE:", m.group(1))

# Check javascript variables
for m in re.finditer(r'(?:var|let|const)?\s*([a-zA-Z0-9_]*price[a-zA-Z0-9_]*)\s*=\s*([^;]+);', text, re.I):
    print("JS VAR:", m.group(1), m.group(2)[:60])
