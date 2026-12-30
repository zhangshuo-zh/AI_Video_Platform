"""Rehearse restic retention on a disposable APFS copy. No apply mode."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import sys

if __package__:
    from . import backup_vault as v
else:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import backup_vault as v


def guard(test):
    if not test:
        raise v.Failure("备份状态或候选清单不一致，停止预演")


def exports(base):
    receipts = {p.stem: v.read_json(p) for p in base.glob("drive-*.json")}
    for receipt in base.glob("*/local.json"):
        name = receipt.parent.name
        data = v.read_json(receipt)
        if name in receipts:
            guard(data == receipts[name])
        receipts[name] = data
    for folder in base.glob("drive-*"):
        if folder.is_dir():
            guard(not folder.is_symlink() and folder.name in receipts)
    return [receipts[name] for name in sorted(receipts)]


def inventory(base):
    names = ["vault.json", "baseline.json", "state.json", "repository/config"]
    names.extend(p.name for p in base.glob("drive-*.json"))
    names.extend(str(p.relative_to(base)) for p in base.glob("*/local.json"))
    names.extend(str(p.relative_to(base)) for p in (base / "repository/snapshots").iterdir())
    return {n: v.site.payload.sha256(v.restricted(base / n)) for n in names}


def bindings(snaps, state, receipts, baseline):
    guard(all(state[k]["state"] == "ok" for k in ("backup", "audit", "drill")))
    current = state["backup"]["success"]
    pins = {current["id"], state["drill"]["success"]["id"]}
    digests = {}
    for item in snaps:
        key = item["id"]
        guard(v.HEX.fullmatch(key) and key not in digests and item["hostname"] == "fastvideo")
        tags = set(item["tags"])
        digest, = [t for t in tags if v.HEX.fullmatch(t)]
        guard(v.TAG in tags)
        if digest == baseline or tags != {digest, v.TAG}:
            pins.add(key)
        digests[key] = digest
    guard(digests.get(current["id"]) == current["sha256"])
    for receipt in receipts:
        key = receipt["snapshot"]
        guard(digests.get(key) == receipt["manifest_sha256"])
        pins.add(key)
    guard(pins <= digests.keys())
    return digests, pins


def propose(vault, verified, pins):
    rows = json.loads(vault.run("forget", "--dry-run", "--json", "--tag", v.TAG,
                                "--group-by", "host", "--keep-daily", "7",
                                "--keep-weekly", "4", "--keep-monthly", "3"))
    guard(isinstance(rows, list) and rows)
    keep, remove = set(), set()
    for group in rows:
        for key, collection in (("keep", keep), ("remove", remove)):
            for item in group[key] or []:
                ident = item["id"]
                guard(ident not in keep and ident not in remove)
                collection.add(ident)
    guard(keep | remove == verified and pins <= verified)
    return {"protected": sorted(pins), "kept": sorted(keep | pins),
            "policy_candidates": sorted(remove), "review_only": sorted(remove - pins)}


def rehearse(base, scratch):
    guard(base.resolve() == base and base.name == ".automatic-v1" and base.is_dir())
    guard(scratch.resolve() == scratch and not scratch.is_relative_to(base.parent)
          and scratch.is_dir() and scratch.stat().st_uid == os.getuid()
          and not scratch.stat().st_mode & 0o077)
    source = v.Vault(base=base)
    v.restricted(base / "vault.json")
    guard((base / "operation.lock").is_file() and not (base / "operation.lock").is_symlink())
    with tempfile.TemporaryDirectory(prefix="rotation-", dir=scratch) as tmp:
        work = Path(tmp)
        v.preflight(work, 35 * v.GIB)
        copy = v.private(work / "vault")
        with source.lock():
            guard(not source.repo.is_symlink() and source.repo.is_dir())
            guard(not any((source.repo / "locks").iterdir()))
            guard(not any(p.is_symlink() for p in source.repo.rglob("*")))
            receipts = exports(base)
            before = inventory(base)
            for name in before:
                if not name.startswith("repository/"):
                    (copy / name).parent.mkdir(mode=0o700, exist_ok=True)
                    shutil.copy2(base / name, copy / name)
            subprocess.run(["/bin/cp", "-cR", str(source.repo), str(copy / "repository")], check=True)
        guard(before == inventory(copy) and receipts == exports(copy))
        vault = v.Vault(base=copy, scratch=work)
        vault.trusted_baseline()
        snapshots = vault.snapshots()
        digests, pins = bindings(snapshots, v.read_json(copy / "state.json"),
                                 exports(copy),
                                 v.read_json(vault.config)["source"])
        guard(set(digests) == {p.name for p in (vault.repo / "snapshots").iterdir()})
        vault.check()
        verified = set()
        for key, digest in digests.items():
            with vault.restored({"id": key, "sha256": digest}):
                verified.add(key)
        guard(verified == set(digests))
        with source.lock():
            guard(inventory(base) == before and exports(base) == receipts)
            report = propose(vault, verified, pins)
            guard(inventory(base) == inventory(copy) == before and exports(base) == receipts)
        return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("vault", type=Path)
    parser.add_argument("scratch", type=Path)
    parser.add_argument("--save-summary", action="store_true", help="把本次成功预演计数写入本机日报目录")
    args = parser.parse_args()
    os.umask(0o077)
    result = rehearse(args.vault.absolute(), args.scratch.absolute())
    if args.save_summary:
        if __package__:
            from . import space_budget
        else:
            import space_budget
        space_budget.save_preview(result, space_budget.dt.date.today())
    print(json.dumps(result))
