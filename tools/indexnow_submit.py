#!/usr/bin/env python3
"""Submit acreperdollar.com URLs to IndexNow (Bing/Yandex et al.).

Run only AFTER the site is deployed and https://acreperdollar.com/<key>.txt
is publicly reachable. Reads the URL list from the built sitemap.
"""
import json
import re
import sys
import urllib.request

HOST = "acreperdollar.com"
KEY = "cd2cb197c09d94477ce66e22c1c6dbc3"
SITEMAP = "site/sitemap.xml"


def main():
    try:
        text = open(SITEMAP, encoding="utf-8").read()
    except OSError as e:
        print(f"cannot read {SITEMAP}: {e} (build first)", file=sys.stderr)
        return 1
    urls = re.findall(r"<loc>(https://[^<]+)</loc>", text)
    if not urls:
        print("no URLs in sitemap", file=sys.stderr)
        return 1
    payload = json.dumps({
        "host": HOST,
        "key": KEY,
        "keyLocation": f"https://{HOST}/{KEY}.txt",
        "urlList": urls,
    }).encode()
    req = urllib.request.Request(
        "https://api.indexnow.org/indexnow", data=payload,
        headers={"Content-Type": "application/json; charset=utf-8"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        print(f"IndexNow: HTTP {resp.status}, submitted {len(urls)} URLs")
    return 0


if __name__ == "__main__":
    sys.exit(main())
