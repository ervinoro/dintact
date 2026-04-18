#!/usr/bin/env python3
import argparse
import sys
from collections import defaultdict
from operator import attrgetter
from pathlib import Path, PurePath
from typing import List, Set

from tqdm import tqdm

from changes import (Added, AddedAppeared, AddedCopied, Appeared, Change,
                     Corrupted, Lost, Modified, ModifiedCopied,
                     ModifiedCorrupted, ModifiedLost, Moved, Removed,
                     RemovedCorrupted, RemovedLost)
from index import Index
from utils import (Entry, hash_compare_files, hash_file, hash_tree,
                   is_relevant, list_dir, walk, yesno)

# noinspection PyShadowingBuiltins
print = tqdm.write


def check(args: argparse.Namespace) -> None:
    """Verify that index matches files, print out any mismatches

    :param args: must have attr cold_dir: str
    """
    cold_dir = Path(args.cold_dir).absolute()
    assert cold_dir.is_dir(), "cold_dir not found!"
    index = Index(cold_dir)
    fail_count = 0

    # Single scandir-walk of cold_dir yields both the progress-bar total
    # (sum of file sizes) and the set of present files (for extras-detection
    # and missing-from-disk detection).
    index_filename = PurePath(Index.FILENAME)
    on_disk: dict[PurePath, Entry] = {}
    total = 0
    for entry in walk(cold_dir):
        rel = PurePath(entry.path.relative_to(cold_dir))
        if rel == index_filename:
            continue
        on_disk[rel] = entry
        total += entry.size

    with tqdm(total=total, unit="B", unit_scale=True) as pbar:
        for p, h in index.items():
            if p not in on_disk:
                print(f"File missing from disk: '{p}'.", file=sys.stderr)
                fail_count += 1
                continue
            if h != hash_file(on_disk[p].path, pbar):
                print(f"Verification failed: '{p}'.", file=sys.stderr)
                fail_count += 1
        for rel in on_disk.keys() - index.keys():
            print(f"File missing from index: '{rel}'.", file=sys.stderr)
            fail_count += 1

    if fail_count == 0:
        print("OK: Data is intact!")
    else:
        print(f"FAIL: There were {fail_count} failures!")


def _compare_files(path: PurePath, hot: Entry, cold: Entry, cold_index: Index, pbar: tqdm) -> List[Change]:
    hot_hash, cold_hash, eq = hash_compare_files(hot.path, cold.path, pbar)
    if eq:
        if path not in cold_index:
            return [AddedCopied(path, hot_hash)]
        elif cold_index[path] != cold_hash:
            return [ModifiedCopied(path, hot_hash)]
        else:
            return []
    else:
        if path not in cold_index:
            return [AddedAppeared(path, hot_hash, hot.size)]
        elif cold_index[path] != cold_hash:
            if hot_hash == cold_index[path]:
                return [Corrupted(path, hot.size)]
            else:
                return [ModifiedCorrupted(path, hot_hash, hot.size)]
        else:
            return [Modified(path, hot_hash, hot.size)]


def _compare_dirs(rel: PurePath, cold_index: Index, hot_dir: Path, cold_dir: Path, sub_index: Index | None,
                  pbar: tqdm) -> List[Change]:
    hot: dict[PurePath, Entry] = {
        PurePath(e.path.name): e for e in list_dir(hot_dir / rel) if is_relevant(e)
    }
    cold: dict[PurePath, Entry] = {
        PurePath(e.path.name): e for e in list_dir(cold_dir / rel) if is_relevant(e)
    }
    indexed: Set[PurePath] = set(sub_index.iterdir()) if sub_index is not None else set()
    changes: List[Change] = []

    # H=1, C=0
    for name in hot.keys() - cold.keys():
        child = rel / name
        i, size = hash_tree(hot[name].path, pbar)
        if child not in cold_index:
            changes.append(Added(child, i, size))
        elif i == cold_index[child]:
            changes.append(Lost(child, size))
        else:
            changes.append(ModifiedLost(child, i, size))

    # H=0, C=1
    for name in cold.keys() - hot.keys():
        child = rel / name
        if child not in cold_index:
            changes.append(Appeared(child))
            pbar.update(sum(e.size for e in walk(cold[name].path)))
        elif hash_tree(cold[name].path, pbar)[0] == cold_index[child]:
            changes.append(Removed(child, cold_index[child]))
        else:
            changes.append(RemovedCorrupted(child, cold_index[child]))

    # H=0, C=0, I=1
    for name in indexed - hot.keys() - cold.keys():
        changes.append(RemovedLost(rel / name))

    # H=1, C=1
    for name in hot.keys() & cold.keys():
        h, c = hot[name], cold[name]
        child = rel / name
        sub = cold_index[child] if child in cold_index else None
        if h.is_file and c.is_file:
            if isinstance(sub, Index):
                raise NotImplementedError("File/Folder name collision")
            changes.extend(_compare_files(child, h, c, cold_index, pbar))
        elif h.is_dir and c.is_dir:
            if isinstance(sub, str):
                raise NotImplementedError("File/Folder name collision")
            changes.extend(_compare_dirs(child, cold_index, hot_dir, cold_dir, sub, pbar))
        else:
            raise NotImplementedError("File/Folder name collision")

    return changes


def walk_trees(path: PurePath, cold_index: Index, hot_dir: Path, cold_dir: Path, pbar: tqdm) -> List[Change]:
    """Compare hot (sub)dir, cold (sub)dir, and cold index. Returns a list of changes required to get them synced.

    It only returns outermost directories/files for each change (except content changes, which it lists all)

    :param path: current relative path
    :param cold_index: the original unchanged cold index
    :param hot_dir: hot base path
    :param cold_dir: cold base path
    :param pbar: will be updated as files get hashed
    :return: All changes between cold and hot directories under current sub path
    """

    sub_index = cold_index[path] if path in cold_index else None
    if isinstance(sub_index, str):
        raise NotImplementedError("File/Folder name collision")
    return _compare_dirs(path, cold_index, hot_dir, cold_dir, sub_index, pbar)


def find_moveds(changes: list[Change]):
    removeds = defaultdict(list)
    addeds = defaultdict(list)
    for change in changes:
        if isinstance(change, Removed) and type(change) is Removed:
            removeds[change.index].append(change)
        elif isinstance(change, Added) and type(change) is Added:
            addeds[change.index].append(change)

    for i in set(removeds).intersection(addeds):
        if len(removeds[i]) != 1 or len(addeds[i]) != 1:
            continue
        changes.append(Moved(addeds[i][0].name, addeds[i][0].index, removeds[i][0]))
        changes.remove(removeds[i][0])
        changes.remove(addeds[i][0])


def ignore_index(changes: list[Change]):
    index = PurePath(Index.FILENAME)
    for change in changes:
        if change.name == index and type(change) is Appeared:
            changes.remove(change)
            return


def find_deduplications(changes: list[Change], index: Index):
    for change in changes:
        if (isinstance(change, Removed) and type(change) is Removed and isinstance(change.index, str)
                and change.index in index.reverse):
            duplicates = [str(path) for path in index.reverse[change.index] if path != change.name]
            change.has_been += f" (cold index has duplicates: {duplicates})"


def sync(args: argparse.Namespace) -> None:
    """Prompt user for each change towards getting hot dir, cold dir and cold index synced

    :param args: must have attrs hot_dir:str and cold_dir: str
    """
    hot_dir, cold_dir = Path(args.hot_dir).absolute(), Path(args.cold_dir).absolute()
    assert hot_dir.is_dir(), "hot_dir not found!"
    assert cold_dir.is_dir(), "cold_dir not found!"

    index = Index(cold_dir)

    # Set up progress bar — one walk per side, size comes from Entry directly
    total = 0
    with tqdm(unit_scale=True, desc="Calculating data size") as pbar:
        for side in (hot_dir, cold_dir):
            for entry in walk(side):
                total += entry.size
                pbar.update()
    with tqdm(total=total, unit="B", unit_scale=True, desc="Detecting changes") as pbar:
        # Find all changes required
        changes = walk_trees(PurePath(), index, hot_dir, cold_dir, pbar)
    ignore_index(changes)
    find_moveds(changes)
    find_deduplications(changes, index)

    if len(changes):
        print(f"Found {len(changes)} changes.")

    # Confirm each change with the user
    changes.sort(key=attrgetter('name'))
    actions: List[Change] = []
    action_total = 0
    for change in changes:
        if change.name.suffix.lower() in ['.jpg']:
            continue
        if yesno(str(change), default=False):
            actions.append(change)
            action_total += change.size

    if not yesno(f"Commence {len(actions)} actions?", False):
        print("Aborted!")
        return

    # Carry out all confirmed changes
    with tqdm(total=action_total, unit="B", unit_scale=True, desc="Applying changes") as pbar:
        for change in actions:
            change.apply(args.hot_dir, args.cold_dir, index, pbar)

    index.store()
    print("OK: Done!")


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    subparsers = parser.add_subparsers(dest='subparser_name', help='command')

    parser_check = subparsers.add_parser('check', help="Verify that all files and checksums match")
    parser_check.add_argument('cold_dir', help=f"Cold backup root dir, must contain {Index.FILENAME}")
    parser_check.set_defaults(func=check)

    parser_sync = subparsers.add_parser('sync', help="Sync hot and cold archive folders")
    parser_sync.add_argument('hot_dir', help="Working copy of the archive, assumed to be newer")
    parser_sync.add_argument('cold_dir', help=f"Cold backup root dir, must contain {Index.FILENAME}")
    parser_sync.set_defaults(func=sync)

    parsed_args = parser.parse_args()
    if parsed_args.subparser_name:
        parsed_args.func(parsed_args)
    else:
        parser.print_help()
