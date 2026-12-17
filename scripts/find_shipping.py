with open("scripts/domeggook_dump.html", "rb") as f:
    import gzip
    data = f.read()
    try:
        data = gzip.decompress(data)
    except:
        pass
    text = data.decode("euc-kr", errors="replace")

import re

# Find shipping cost in text
deli = re.findall(r'(\d[\d,]+)\s*원\s*(?:\([^\)]*선결제|\([^\)]*착불|\(무료배송|\b배송비\b)', text)
print("Deli matches:", deli)

# Search "기본배송비" or "배송비 :"
for m in re.finditer(r'배송비[^\d]{1,20}([\d,]+)\s*원', text):
    print("Shipping match:", m.group(0))

for m in re.finditer(r'(?:무료배송|선결제|착불)[^\n<]{0,40}', text):
    print("Delivery term:", m.group(0).strip())
