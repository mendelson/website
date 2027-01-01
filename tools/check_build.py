#!/usr/bin/env python3
"""
Post-build checks for the generated site.  Standard library only.

    python3 tools/check_build.py

Rebuilds into public/ and then asserts things about the *output*, which is the
only place the failures below are visible:

  * an unsubstituted {{PLACEHOLDER}} shipping to production — the GA id became
    one of those, so a missed .replace() would silently disable analytics on
    whichever page forgot it;
  * a page, redirect or short link that the registry claims and the output
    does not have;
  * a tracked short link whose stub lost its measurement (the GA id, the
    short_link_click event, or the code itself) and so reports nothing while
    still redirecting perfectly — the failure nobody notices, because the link
    keeps working;
  * a tracked short link that stopped POSTing to the short-link counter, or
    a counter URL that is still a placeholder — GA4 drops un-consented hits
    from its reports, so the counter is the only number that sees every scan
    (see SHORT_LINK_COUNTER_URL in build.py);
  * consent wiring that has quietly regressed — the family cookie helpers, the
    banner-version gate, the banner's own disclosure of the demographic
    signals, and its link to the policy.  Each of those has been broken here
    at least once, and none of them show up as a visible defect;
  * a page without its icon lines, or a missing icon file.

Every check reports a COUNT and a zero count fails: a checker that silently
checked nothing is the worst possible pass.
"""
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import build  # noqa: E402  (path has to be set first)

failures = []


def check(label, condition, detail=""):
    if not condition:
        failures.append("{}{}".format(label, (" — " + detail) if detail else ""))


def read_out(url):
    path = build.out_path_for(url)
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as f:
        return f.read()


def main():
    build.build()
    print("\n--- checks ---")

    # 1. No unsubstituted placeholders anywhere in the output.
    scanned = leftover = 0
    for root, _dirs, files in os.walk(build.OUT):
        for name in files:
            if not name.endswith((".html", ".xml", ".txt")):
                continue
            scanned += 1
            path = os.path.join(root, name)
            with open(path, encoding="utf-8") as f:
                found = re.findall(r"\{\{[A-Z_]+\}\}", f.read())
            if found:
                leftover += 1
                failures.append("unsubstituted {} in {}".format(
                    sorted(set(found)), os.path.relpath(path, build.OUT)))
    check("no file scanned for placeholders", scanned > 0)
    print("placeholders : {} files scanned, {} with leftovers".format(scanned, leftover))

    # 2. Every registered page rendered.
    for _slug, url, title, *_ in build.PAGES:
        html = read_out(url)
        check("page {} missing".format(url), html is not None)
        if html:
            check("page {} lost its GA tag".format(url),
                  build.GA_MEASUREMENT_ID in html)
            check("page {} lost its title".format(url), "<title>" in html)
    check("no pages registered", len(build.PAGES) > 0)
    print("pages        : {} rendered".format(len(build.PAGES)))

    # 3. Every redirect points where the registry says.
    for src, target in build.REDIRECTS.items():
        html = read_out(src)
        check("redirect {} missing".format(src), html is not None)
        if html:
            link = target if target.startswith(("http://", "https://")) else build.BASE + target
            check("redirect {} does not point at {}".format(src, target),
                  link.replace("&", "&amp;") in html)
    check("no redirects registered", len(build.REDIRECTS) > 0)
    print("redirects    : {} written".format(len(build.REDIRECTS)))

    # 4. Every tracked short link still measures what it claims to.
    for src, (target, to_site) in build.TRACKED_SHORT_LINKS.items():
        code = src.strip("/")
        html = read_out(src)
        check("short link {} missing".format(src), html is not None)
        if not html:
            continue
        for what, needle in (
                ("the GA measurement id", build.GA_MEASUREMENT_ID),
                ("the short_link_click event", "'short_link_click'"),
                ("its code", "code:'{}'".format(code)),
                ("its to_site", "to_site:'{}'".format(to_site)),
                ("its destination", 'href="{}"'.format(target.replace("&", "&amp;"))),
                ("the no-JS meta refresh", 'http-equiv="refresh"'),
                ("noindex", 'content="noindex"')):
            check("short link {} lost {}".format(src, what), needle in html)
        check("short link {} is indexable".format(src), "noindex" in html)
        # The counter.  Every needle is a property the count depends on: the
        # URL; no cookies sent (the "no identifier" promise in the privacy
        # policy); keepalive, or the navigation cancels the POST; and the
        # webdriver guard, or our own browser checks count as people.
        for what, needle in (
                ("the counter POST", "fetch('{}'".format(build.SHORT_LINK_COUNTER_URL)),
                ("credentials:'omit'", "credentials:'omit'"),
                ("keepalive", "keepalive:true"),
                ("the webdriver guard", "!navigator.webdriver"),
                ("the counted code", "b.set('code','{}')".format(code)),
                ("the device type", "b.set('type',"),
                ("the OS family", "b.set('os',"),
                ("the browser family", "b.set('browser',"),
                ("the time zone", "b.set('tz',")):
            check("short link {} lost {}".format(src, what), needle in html)
        # What the stub sends is a closed set: a new b.set() here is a new
        # field about the visitor, and has to be added on purpose.
        fields = sorted(set(re.findall(r"b\.set\('([a-z]+)'", html)))
        check("short link {} sends {} — expected exactly code, to, lang, type, "
              "os, browser, tz".format(src, fields),
              fields == sorted(["code", "to", "lang", "type", "os", "browser", "tz"]))
    check("no tracked short links registered", len(build.TRACKED_SHORT_LINKS) > 0)
    print("short links  : {} written".format(len(build.TRACKED_SHORT_LINKS)))

    # 4b. The counter URL is a real deployment, and the only one build.py
    # names: deploy-appsscript.yml derives DEPLOYMENT_ID from this file and
    # refuses anything but exactly one /exec URL in it.
    check("SHORT_LINK_COUNTER_URL is not a deployed /exec URL",
          re.fullmatch(r"https://script\.google\.com/macros/s/[A-Za-z0-9_-]{20,}/exec",
                       build.SHORT_LINK_COUNTER_URL) is not None,
          build.SHORT_LINK_COUNTER_URL)
    with open(build.__file__, encoding="utf-8") as f:
        execs = set(re.findall(r"https://script\.google\.com/macros/s/[A-Za-z0-9_-]+/exec", f.read()))
    check("build.py names {} /exec URLs, the deploy needs exactly 1".format(len(execs)),
          len(execs) == 1, ", ".join(sorted(execs)))
    # The deploy's SCRIPT_ID pin (a bound script cannot be found any other
    # way) must be a real id, or the monthly redeploy fails — or worse, had
    # the helper not verified pins, would push into some other project.
    wf = os.path.join(os.path.dirname(build.__file__), ".github", "workflows",
                      "deploy-appsscript.yml")
    with open(wf, encoding="utf-8") as f:
        pin = re.search(r"^\s*SCRIPT_ID:\s*(\S+)\s*$", f.read(), re.M)
    check("deploy-appsscript.yml has no real SCRIPT_ID pin",
          pin is not None and re.fullmatch(r"[A-Za-z0-9_-]{30,}", pin.group(1)) is not None,
          pin.group(1) if pin else "no SCRIPT_ID line")
    print("counter      : {}".format(build.SHORT_LINK_COUNTER_URL))

    # 5. Consent has to survive a careless edit.  Each of these was a real
    # defect at some point: consent kept per-origin so the other two family
    # sites ignored it, a banner that grants the demographic signals without
    # naming them, and a short-link stub that forgot to read the record at all.
    consent_pages = 0
    for _slug, url, *_ in build.PAGES:
        html = read_out(url)
        if not html:
            continue
        consent_pages += 1
        for what, needle in (
                ("the family consent cookie reader", "mmConsentGet"),
                ("the consent writer", "mmConsentSet"),
                ("the banner version gate", "mm_consent_v"),
                ("the banner's demographic disclosure", "age, gender and interest"),
                ("the banner's privacy-policy link", "/privacy_policy/")):
            check("page {} lost {}".format(url, what), needle in html)
        # Defining the helper is not using it: a head block that reads
        # localStorage directly is the per-origin bug coming back.
        check("page {} reads consent from localStorage instead of the family "
              "cookie".format(url),
              "localStorage.getItem('mm_consent')" not in html)
    check("no page checked for consent wiring", consent_pages > 0)
    print("consent      : {} pages checked".format(consent_pages))

    for src in build.TRACKED_SHORT_LINKS:
        html = read_out(src) or ""
        check("short link {} does not read the family consent record".format(src),
              "mmG('mm_consent')" in html)
        check("short link {} ignores the banner version".format(src),
              "mm_consent_v" in html)

    # 6. No page without its icon in the browser (owner, 2026-12-30).  The
    # pages declare the family's four lines; the redirect stubs declare none
    # and rely on /favicon.ico at the root, so that file has to ship too.
    icon_pages = 0
    for path in [build.out_path_for(u) for _, u, *_ in build.PAGES] + [os.path.join(build.OUT, "404.html")]:
        url = "/" + os.path.relpath(path, build.OUT)
        if not os.path.exists(path):
            failures.append("page {} missing".format(url))
            continue
        with open(path, encoding="utf-8") as f:
            html = f.read()
        icon_pages += 1
        for name in ("favicon.ico", "favicon-32.png", "favicon-192.png", "favicon-180.png"):
            check("page {} has no icon line for {}".format(url, name),
                  re.search(r'<link rel="(?:icon|apple-touch-icon)"[^>]*href="[^"]*/assets/images/'
                            + re.escape(name) + '"', html) is not None)
            check("icon file {} missing".format(name),
                  os.path.exists(os.path.join(build.OUT, "assets", "images", name)))
    check("no page checked for its icon", icon_pages > 0)
    root_icon = os.path.join(build.OUT, "favicon.ico")
    check("/favicon.ico missing at the root, so the redirects have no icon",
          os.path.exists(root_icon) and os.path.getsize(root_icon) > 0)
    print("icons        : {} pages checked, and /favicon.ico".format(icon_pages))

    # 7. The registries must not fight over the same output path.
    urls = [u for _, u, *_ in build.PAGES] + list(build.REDIRECTS) + list(build.TRACKED_SHORT_LINKS)
    dupes = sorted({u for u in urls if urls.count(u) > 1})
    check("two registries claim the same URL", not dupes, ", ".join(dupes))
    print("url conflicts: {}".format(len(dupes)))

    print()
    if failures:
        for f in failures:
            print("FAIL  " + f)
        print("\n{} check(s) failed.".format(len(failures)))
        return 1
    print("All checks passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
