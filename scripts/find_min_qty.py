with open("scripts/domeggook_dump.html", "rb") as f:
    import gzip
    data = f.read()
    try:
        data = gzip.decompress(data)
    except:
        pass
    text = data.decode("euc-kr", errors="replace")

import re

# Find min purchase qty
qty = re.findall(r'최소[^\d]{0,10}(\d+)개', text)
print("Min qty:", qty)

# Search "최소구매"
for m in re.finditer(r'.{0,30}최소구매.{0,50}', text):
    print("Min purchase snippet:", m.group(0))

for m in re.finditer(r'.{0,30}baseAmtDome.{0,50}', text):
    print("baseAmtDome snippet:", m.group(0))
