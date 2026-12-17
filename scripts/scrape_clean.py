import urllib.request
import gzip

url = "https://www.domeggook.com/70493608?from=lstBiz"
headers = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "ko-KR,ko;q=0.9",
}
req = urllib.request.Request(url, headers=headers)
with urllib.request.urlopen(req, timeout=10) as resp:
    data = resp.read()
    if resp.info().get("Content-Encoding") == "gzip":
        data = gzip.decompress(data)
    
    text = data.decode("euc-kr", errors="replace")
    import re
    print("PAGE TITLE:", re.search(r"<title>(.*?)</title>", text).group(1))
    
    # Extract item subject
    subj = re.search(r'name="itemTitle"[^>]*value="(.*?)"', text)
    if not subj:
        subj = re.search(r'<meta property="og:title" content="(.*?)"', text)
    print("ITEM SUBJECT:", subj.group(1) if subj else "NOT FOUND")

    # Extract price
    price = re.search(r'id="basisPrice"[^>]*value="(.*?)"', text)
    if not price:
        price = re.search(r'name="price"[^>]*value="(.*?)"', text)
    print("BASIS PRICE:", price.group(1) if price else "NOT FOUND")

    # Extract image
    img = re.search(r'<meta property="og:image" content="(.*?)"', text)
    print("IMAGE URL:", img.group(1) if img else "NOT FOUND")

    # Find text around price
    for m in re.finditer(r'<span class="price[^"]*">(.*?)</span>', text, re.I):
        print("PRICE SPAN:", m.group(1))

    # Print raw lines containing '가격' or '단가'
    for line in text.splitlines():
        if any(w in line for w in ["구매수량별", "판매단가", "단가", "배송비"]):
            clean = re.sub(r'<[^>]+>', ' ', line).strip()
            if clean:
                print("INFO LINE:", clean[:100])
