#!/usr/bin/env python3
"""Check the built site in dist/ for broken internal links and base-path slips.

Run after `npm run build`:  python3 scripts/check-dist.py [dist]

The site is served under a base path (astro.config.mjs `base`, /Luke-site),
so a root-relative link without it works in `npm run dev` and 404s on
GitHub Pages. This fails when any page, stylesheet, script or the web
manifest points at:
  * a root-relative path that doesn't start with the base, or
  * a path under the base (or an absolute URL on `site`) with no file in dist.
Stdlib only.
"""
import html.parser
import json
import os
import re
import sys
from urllib.parse import unquote, urljoin, urlsplit

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def astro_config():
    with open(os.path.join(REPO, "astro.config.mjs"), encoding="utf-8") as f:
        text = f.read()
    site = re.search(r"""\bsite\s*:\s*['"]([^'"]+)['"]""", text)
    base = re.search(r"""\bbase\s*:\s*['"]([^'"]+)['"]""", text)
    return (site.group(1).rstrip("/") if site else ""), ("/" + base.group(1).strip("/")) if base else ""


SITE, BASE = astro_config()
URL_ATTRS = {"href", "src", "poster", "action", "data-href"}
META_URLS = {"og:image", "og:url", "twitter:image", "og:image:secure_url"}


class Refs(html.parser.HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.refs = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        line = self.getpos()[0]
        for k, v in attrs:
            if not v:
                continue
            if k in URL_ATTRS:
                self.refs.append((line, v))
            elif k in ("srcset", "imagesrcset"):
                self.refs += [(line, p.strip().split()[0]) for p in v.split(",") if p.strip()]
        if tag == "meta" and (a.get("property") or a.get("name")) in META_URLS and a.get("content"):
            self.refs.append((line, a["content"]))

    handle_startendtag = handle_starttag


def target(dist, path):
    """True if a URL path (already under BASE) is served from dist."""
    rel = unquote(path)[len(BASE):].lstrip("/")
    full = os.path.join(dist, rel)
    if os.path.isfile(full):
        return True
    return os.path.isfile(os.path.join(full, "index.html"))


def check_ref(dist, page_url, ref):
    """Return a problem string, or None."""
    if ref.startswith(("#", "mailto:", "tel:", "data:", "javascript:", "blob:")):
        return None
    u = urlsplit(ref)
    if u.scheme or u.netloc:
        if not SITE or not (u.scheme + "://" + u.netloc).rstrip("/") == SITE:
            return None  # another site
        path = u.path or "/"
        if BASE and not (path == BASE or path.startswith(BASE + "/")):
            return None  # another project site on the same host
    elif ref.startswith("/"):
        path = u.path
    else:
        path = urlsplit(urljoin(page_url, ref)).path
    if BASE and not (path == BASE or path.startswith(BASE + "/")):
        return f"{ref} is missing the {BASE} base path (use withBase())"
    if not target(dist, path):
        return f"{ref} has no file in dist"
    return None


def main(dist):
    if not os.path.isdir(dist):
        print(f"{dist} not found; run `npm run build` first")
        return 2
    problems, count = [], 0
    for dirpath, _, names in os.walk(dist):
        for name in sorted(names):
            full = os.path.join(dirpath, name)
            rel = os.path.relpath(full, dist).replace(os.sep, "/")
            # The URL this file is served at, for resolving relative refs.
            page = BASE + "/" + (rel[: -len("index.html")] if rel.endswith("index.html") else rel)
            refs = []
            if name.endswith(".html"):
                p = Refs()
                with open(full, encoding="utf-8") as f:
                    p.feed(f.read())
                refs = p.refs
            elif name.endswith(".css"):
                with open(full, encoding="utf-8") as f:
                    text = f.read()
                refs = [(text.count("\n", 0, m.start()) + 1, m.group(1).strip())
                        for m in re.finditer(r"""url\(\s*["']?([^"')]+)["']?\s*\)""", text)]
            elif name.endswith(".webmanifest"):
                with open(full, encoding="utf-8") as f:
                    m = json.load(f)
                for key in ("start_url", "scope"):
                    if key in m:
                        refs.append((0, m[key]))
                refs += [(0, i["src"]) for i in m.get("icons", []) + m.get("screenshots", []) if "src" in i]
            elif name.endswith(".js"):
                with open(full, encoding="utf-8") as f:
                    text = f.read()
                # Client scripts navigate with string paths; flag any that name
                # a page or file that exists but skip the base. A literal passed
                # straight into a call, like withBase("/about/"), is fine.
                for m in re.finditer(r"""(?<!\()["'`](/[\w./-]*)["'`]""", text):
                    path = m.group(1)
                    if path == "/" or path.startswith(BASE + "/") or path == BASE:
                        continue
                    if os.path.isfile(os.path.join(dist, path.lstrip("/"))) or os.path.isfile(os.path.join(dist, path.lstrip("/"), "index.html")):
                        problems.append(f"{rel}: {path} is missing the {BASE} base path (use withBase())")
                continue
            for line, ref in refs:
                count += 1
                why = check_ref(dist, page, ref)
                if why:
                    problems.append(f"{rel}:{line}: {why}")
    for p in problems:
        print("BROKEN: " + p)
    print(f"checked {count} references in {dist}: {len(problems)} problems (base {BASE or '/'}, site {SITE or '-'})")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else os.path.join(REPO, "dist")))
