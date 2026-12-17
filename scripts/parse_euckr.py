import re

with open("scripts/domeggook_dump.html", "rb") as f:
    raw = f.read()

# Try EUC-KR / CP949
try:
    text_euckr = raw.decode("euc-kr")
    print("EUC-KR Title:", re.search(r"<title>(.*?)</title>", text_euckr).group(1))
    print("EUC-KR OG Title:", re.search(r'<meta property="og:title" content="(.*?)"', text_euckr).group(1))
    
    # Search for price patterns
    for m in re.finditer(r'([^\n<]{2,20})\s*:\s*<strong>([\d,]+)</strong>\s*원', text_euckr):
        print("Label/Price:", m.group(1).strip(), m.group(2).strip())
    
    # Find all occurrences of '원' with digits
    digits_won = re.findall(r'(\b\d{1,3}(?:,\d{3})+\b)\s*원', text_euckr)
    print("Digits with won:", digits_won[:15])

    # Find stock qty
    stock = re.findall(r'재고[^\d]{1,10}(\d[\d,]+)', text_euckr)
    print("Stock:", stock)

    # Find shipping fee
    shipping = re.findall(r'배송비[^\d]{1,15}(\d[\d,]+)', text_euckr)
    print("Shipping:", shipping)

except Exception as e:
    print("Decoding error:", e)
