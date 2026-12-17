with open("scripts/domeggook_dump.html", "rb") as f:
    import gzip
    data = f.read()
    try:
        data = gzip.decompress(data)
    except:
        pass
    text = data.decode("euc-kr", errors="replace")

import re

# Find all integers between 10,000 and 30,000
nums = set(re.findall(r'\b(1[0-9]{4}|2[0-9]{4})\b', text))
print("Candidate prices in page:", sorted(list(nums)))
