import re
import urllib.request

url = "https://www.domeggook.com/70493608?from=lstBiz"
headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
req = urllib.request.Request(url, headers=headers)

try:
    with urllib.request.urlopen(req, timeout=10) as resp:
        html = resp.read().decode("utf-8", errors="ignore")

        # Extract title
        title_match = re.search(r"<title>(.*?)</title>", html, re.I)
        print("TITLE:", title_match.group(1) if title_match else "None")

        # Extract OG title & image
        og_title = re.search(r'<meta property="og:title" content="(.*?)"', html, re.I)
        og_image = re.search(r'<meta property="og:image" content="(.*?)"', html, re.I)
        print("OG TITLE:", og_title.group(1) if og_title else "None")
        print("OG IMAGE:", og_image.group(1) if og_image else "None")

        # Look for Domeggook price
        # Price is usually in specific class or span
        prices = re.findall(r'(\d[\d,]+)\s*원', html)
        print("PRICES FOUND:", prices[:15])

        # Write html to temporary file to inspect structure if needed
        with open("scripts/domeggook_dump.html", "w", encoding="utf-8") as f:
            f.write(html)
        print("HTML dumped successfully")
except Exception as e:
    print("ERROR:", e)
