#!/usr/bin/env python3
"""
Works out which release definitions a pipeline run should handle. Shared by GitHub Actions and Azure DevOps.

  python3 ci/discover.py                 GitHub Actions: writes matrix=... and any=true|false to $GITHUB_OUTPUT
  python3 ci/discover.py --env Test      prints the Test definitions, one path per line (Azure DevOps / shell use)

Which definitions:
  - DEFINITION (environment variable): that one file only (a manual run).
  - otherwise the InterfaceDefs/*.mf.Test and *.mf.Prod files added, modified or renamed since BASE_SHA
    (optional: the commit before the push, which covers pushes of several commits),
    or, when BASE_SHA is not given, by the last commit alone (HEAD compared with HEAD^1).
    Plain git diff: no third-party action. Needs the history: fetch-depth 2, or the full history for BASE_SHA.

The environment comes from the file suffix. Test files come before Prod files.
"""
import argparse
import json
import os
import re
import subprocess
import sys

PATTERN = re.compile(r"^InterfaceDefs/[^/]+\.mf\.(Test|Prod)$")
ORDER = {"Test": 0, "Prod": 1}


def git(*args):
    return subprocess.run(["git", *args], capture_output=True, text=True)


def base_commit():
    given = os.environ.get("BASE_SHA", "").strip()
    if given and set(given) != {"0"}:                           # all zeros = a new branch: no usable "before"
        if git("cat-file", "-e", f"{given}^{{commit}}").returncode == 0:
            return given
        print(f"WARNING: BASE_SHA {given} is not in this checkout (too shallow?); comparing with the previous commit only",
              file=sys.stderr)
    return git("rev-parse", "-q", "--verify", "HEAD^1").stdout.strip() or git("hash-object", "-t", "tree", "/dev/null").stdout.strip()


def changed_files():
    out = git("diff", "--name-only", "-z", "--diff-filter=AMR", base_commit(), "HEAD", "--", "InterfaceDefs")
    if out.returncode != 0:
        sys.exit(f"git diff failed: {out.stderr.strip()}")
    return [f for f in out.stdout.split("\0") if f]


def select():
    explicit = os.environ.get("DEFINITION", "").strip()
    if explicit:
        if not PATTERN.match(explicit):
            sys.exit(f"'{explicit}' is not a release definition: expected InterfaceDefs/<name>.mf.Test or InterfaceDefs/<name>.mf.Prod")
        if not os.path.isfile(explicit):
            sys.exit(f"'{explicit}' does not exist in this checkout")
        files = [explicit]
    else:
        files = [f for f in changed_files() if PATTERN.match(f)]
    return sorted(({"file": f, "environment": PATTERN.match(f).group(1)} for f in files),
                 key=lambda d: (ORDER[d["environment"]], d["file"]))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--env", choices=sorted(ORDER), help="print this environment's definitions, one per line")
    args = ap.parse_args()
    include = select()
    if args.env:
        mine = [d["file"] for d in include if d["environment"] == args.env]
        print(f"{len(mine)} {args.env} release definition(s): " + (", ".join(mine) or "none"), file=sys.stderr)
        for f in mine:
            print(f)
        return
    matrix = json.dumps({"include": include}, separators=(",", ":"))
    print(f"{len(include)} release definition(s): " + (", ".join(d["file"] for d in include) or "none"))
    out = os.environ.get("GITHUB_OUTPUT")
    if out:
        with open(out, "a", encoding="utf-8") as fh:
            fh.write(f"matrix={matrix}\nany={'true' if include else 'false'}\n")
    else:
        print(matrix)


if __name__ == "__main__":
    main()
