#!/usr/bin/python3
"""Quorate - the offline installer's kickstart: an edition's kickstart with its sources block (# BEGIN sources ...
# END sources) replaced by the repository on the image itself, so the install needs no network. Any base: the
repository on the image holds every package of the edition (base, updates, EPEL, Docker CE, Quorate).

  offline-ks.py quorate.ks > quorate-offline.ks      (build/editions.py kickstart EDITION --offline does the same)
"""
import sys

OFFLINE_SOURCES = """# Offline image: every package of this edition is on the image (quorate-repo/), with the package groups.
url --url=file:///run/install/repo/quorate-repo
"""


def offline(text: str) -> str:
    begin, end = "# BEGIN sources\n", "# END sources\n"
    if text.count(begin) != 1 or text.count(end) != 1 or text.index(begin) > text.index(end):
        raise SystemExit("offline-ks: the kickstart needs exactly one '# BEGIN sources' ... '# END sources' block")
    head, rest = text.split(begin, 1)
    _, tail = rest.split(end, 1)
    return head + begin + OFFLINE_SOURCES + end + tail


if __name__ == "__main__":
    sys.stdout.write(offline(open(sys.argv[1], encoding="utf-8").read()))
