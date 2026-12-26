"""Check tracked files or Git history for common secret and fixture patterns."""
import argparse
import re
import subprocess
from pathlib import PurePosixPath

PATTERNS = {
    "github-token": rb"(?:gh[pousr]_[A-Za-z0-9_]{30,}|github_pat_[A-Za-z0-9_]{40,})",
    "groq-key": rb"gsk_[A-Za-z0-9]{30,}",
    "google-key": rb"AIza[0-9A-Za-z_-]{35}",
    "aws-key": rb"AKIA[0-9A-Z]{16}",
    "private-key": rb"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----",
    "credential-url": rb"postgres(?:ql)?(?:\+psycopg)?://[^\s/:]+:[^\s/@]+@[^\s/]+",
}
TEST_URL = b"postgresql+psycopg://rescue:test-only@localhost:5432/rescue_test"
TEST_AUTHORITY = TEST_URL.rsplit(b"/", 1)[0]
ALLOWED_SYNTHETIC_FILES = {"evals/ood_synthetic.jsonl"}


def findings(path, data):
    name = PurePosixPath(path).name.lower()
    if (name == ".env" or (name.startswith(".env.") and name != ".env.example")
            or (name.endswith((".jsonl", ".db", ".sqlite", ".sqlite3", ".pem", ".key"))
                and path not in ALLOWED_SYNTHETIC_FILES)):
        yield "sensitive-file"
    for rule, pattern in PATTERNS.items():
        for match in re.finditer(pattern, data):
            if rule == "credential-url" and match.group() == TEST_AUTHORITY:
                continue
            # Historical restore drill used an interpolated, ephemeral password.
            if (rule == "credential-url" and path == "evals/restore_drill.py"
                    and match.group() == b"postgresql+psycopg://" + b"drill:{password}@127.0.0.1:{port}"):
                continue
            yield rule
            break


def git(*args):
    return subprocess.check_output(["git", *args])


def scan(history):
    if not history:
        from pathlib import Path
        for raw in git("ls-files", "-z").split(b"\0"):
            if raw:
                path = raw.decode("utf-8", "surrogateescape")
                file = Path(path)
                if file.is_file():
                    for rule in findings(path, file.read_bytes()):
                        yield path, rule
        return
    paths = {}
    for line in git("rev-list", "--objects", "--all").decode("utf-8", "surrogateescape").splitlines():
        identifier, _, path = line.partition(" ")
        if path:
            paths[identifier] = path
    checks = subprocess.run(["git", "cat-file", "--batch-check=%(objectname) %(objecttype) %(objectsize)"],
        input=("\n".join(paths) + "\n").encode(), stdout=subprocess.PIPE, check=True)
    process = subprocess.Popen(["git", "cat-file", "--batch"], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    try:
        for line in checks.stdout.decode().splitlines():
            identifier, kind, size = line.split()
            if kind != "blob":
                continue
            if int(size) > 10_000_000:
                yield paths[identifier], "large-blob-review"
                continue
            process.stdin.write((identifier + "\n").encode())
            process.stdin.flush()
            header = process.stdout.readline().split()
            data = process.stdout.read(int(header[2]))
            process.stdout.read(1)
            for rule in findings(paths[identifier], data):
                yield paths[identifier], rule
    finally:
        process.stdin.close()
        process.wait()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--history", action="store_true")
    args = parser.parse_args()
    issues = list(scan(args.history))
    for path, rule in issues:
        print(f"{rule}: {path}")
    print(f"Secret scan finished with {len(issues)} potential issues.")
    raise SystemExit(bool(issues))


if __name__ == "__main__":
    main()
