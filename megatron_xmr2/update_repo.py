"""Install a dashboard update without rebasing the working checkout."""
import os
import subprocess
import sys
from pathlib import Path
from uuid import uuid4


def install(repo: Path) -> bool:
    def git(*args):
        result = subprocess.run(["git", "--literal-pathspecs", *args], cwd=repo, capture_output=True)
        if result.returncode:
            raise RuntimeError(result.stderr.decode(errors="replace").strip() or
                               result.stdout.decode(errors="replace").strip() or
                               f"git {args[0]} failed")
        return result.stdout

    if git("branch", "--show-current").strip() != b"main":
        raise RuntimeError("Switch to main and finish any pending Git operation.")
    for name in ("MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "rebase-merge",
                 "rebase-apply", "sequencer"):
        if (repo / git("rev-parse", "--git-path", name).decode().strip()).exists():
            raise RuntimeError(f"Finish the pending Git operation ({name}) first.")

    git("fetch", "--quiet", "origin", "refs/heads/main:refs/remotes/origin/main")
    head = git("rev-parse", "HEAD").decode().strip()
    target = git("rev-parse", "refs/remotes/origin/main").decode().strip()
    common = git("merge-base", head, target).decode().strip()
    if common == target:
        return False
    if common != head:
        raise RuntimeError("Local main and origin/main have diverged. Resolve the local commits before updating.")

    changes = git("status", "--porcelain=v1", "-z", "--no-renames",
                  "--untracked-files=all")
    local = {entry[3:]: entry[:2] for entry in changes.split(b"\0") if entry}
    incoming = set(git("diff", "--name-only", "-z", "--no-renames",
                       head, target).split(b"\0")) - {b""}
    blockers = sorted(path for path in local if any(
        path == other or path.startswith(other + b"/") or other.startswith(path + b"/")
        for other in incoming
    ))
    matched = []
    for path in blockers[:]:
        # A previously local-only module may now be part of the release.
        # Stage only a regular file whose contents and executable bit match exactly.
        if path in incoming and local[path] == b"??":
            name = os.fsdecode(path)
            entry = git("ls-tree", "-z", target, "--", name).partition(b"\t")[0].split()
            candidate = repo / name
            if (len(entry) == 3 and entry[0] in (b"100644", b"100755")
                    and candidate.is_file() and not candidate.is_symlink()
                    and bool(candidate.stat().st_mode & 0o111) == (entry[0] == b"100755")
                    and git("hash-object", "--", name).strip() == entry[2]):
                blockers.remove(path)
                matched.append(name)
            continue
        # An already-published local edit can be absorbed by the fast-forward.
        if path in incoming and local[path] in {b" M", b"M "} and not git(
            "diff", "--name-only", "-z", target, "--", os.fsdecode(path)
        ):
            blockers.remove(path)
            if local[path] == b" M":
                matched.append(os.fsdecode(path))
    if blockers:
        raise RuntimeError("Update overlaps local files: " +
                           ", ".join(repr(path.decode(errors="backslashreplace"))
                                     for path in blockers))

    backup = git("stash", "create", "MEGATRON update backup").decode().strip()
    checkpoint = f"refs/megatron/update-backups/{uuid4().hex}"
    git("update-ref", checkpoint + "/head", head)
    if backup:
        git("update-ref", checkpoint + "/tracked", backup)
    if git("rev-parse", "HEAD").decode().strip() != head:
        raise RuntimeError("HEAD changed during update. Retry after Git activity finishes.")
    staged_matches = False
    try:
        if matched:
            git("add", "--", *matched)
            staged_matches = True
            if git("diff", "--cached", "--name-only", "-z", target, "--", *matched):
                raise RuntimeError("Local artwork changed during update. Retry when editing finishes.")
        git("merge", "--ff-only", "--no-autostash", "--no-overwrite-ignore", target)
    except RuntimeError as exc:
        if staged_matches and git("rev-parse", "HEAD").decode().strip() == head:
            try:
                git("restore", "--staged", "--source=" + head, "--", *matched)
            except RuntimeError as restore_error:
                raise RuntimeError(f"{exc}\nIndex recovery failed: {restore_error}\n"
                                   f"Backup refs: {checkpoint}") from exc
        raise RuntimeError(f"{exc}\nBackup refs: {checkpoint}") from exc
    return True


if __name__ == "__main__":
    try:
        print("installed" if install(Path.cwd()) else "current")
    except (RuntimeError, OSError) as exc:
        sys.exit(str(exc))
