with open("scripts/domeggook_dump.html", "rb") as f:
    raw = f.read()

import re

# Inspect charset meta
print("Charset tag:", re.findall(b'<meta[^>]+charset=[^>]+>', raw, re.I))

# Try cp949 with ignore/replace
text = raw.decode("cp949", errors="replace")
title = re.search(r"<title>(.*?)</title>", text, re.I)
print("TITLE CP949:", title.group(1) if title else "None")

# Print lines with '원'
lines_won = [line.strip() for line in text.split("\n") if "원" in line and any(c.isdigit() for c in line)]
for l in lines_won[:15]:
    print("LINE:", l[:120])
