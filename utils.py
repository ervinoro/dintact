import itertools
import os
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Generator, Iterator, Tuple, Union

import xxhash
from tqdm import tqdm

from index import Index

# noinspection PyShadowingBuiltins
print = tqdm.write

CHUNK_SIZE: int = 4096


@dataclass(frozen=True, slots=True)
class Entry:
    """One filesystem entry as reported by os.scandir.

    path: joined with the scandir root; absolute iff the root was absolute.
    is_dir / is_file: follow symlinks (matches pre-refactor walk behavior).
    size: st_size for files; 0 for directories and non-file entries.

    Broken symlinks and exotic entries (sockets, FIFOs, ...) surface with
    both is_dir=False and is_file=False. Callers filter or skip them.
    """
    path: Path
    is_dir: bool
    is_file: bool
    size: int


def list_dir(root: Path) -> Iterator[Entry]:
    """One directory level, as Entries.

    On Windows, DirEntry.is_dir/is_file/stat read from the FindNextFile
    cache — zero per-entry syscalls. On Linux/macOS, one stat per file
    (unavoidable for size; d_type doesn't include it).
    """
    with os.scandir(root) as scan:
        for e in scan:
            is_dir = e.is_dir()
            is_file = e.is_file()
            size = e.stat().st_size if is_file else 0
            yield Entry(Path(e.path), is_dir=is_dir, is_file=is_file, size=size)


def walk(root: Path) -> Iterator[Entry]:
    """Recursive file Entries under root.

    Non-file, non-dir entries (broken symlinks, sockets, ...) are skipped.
    The pre-refactor walk raised ValueError on those; skipping is friendlier
    and matches os.walk's default.
    """
    if root.is_file():
        # Support walk(file) for callers like cp(file, ...) and
        # hash_tree(file). Single-entry path, one stat.
        st = root.stat()
        yield Entry(root, is_dir=False, is_file=True, size=st.st_size)
        return
    for entry in list_dir(root):
        if entry.is_file:
            yield entry
        elif entry.is_dir:
            yield from walk(entry.path)


def is_relevant(path: Path) -> bool:
    # C3 flips this to take Entry; keeping the Path signature here because
    # _compare_dirs still uses iterdir() at the C2 checkpoint.
    if not (path.is_file() or any(path.iterdir())):
        return False
    return True


def slurp(filename: Path, pbar: tqdm, chunk_size: int = CHUNK_SIZE) -> Generator[bytes, None, None]:
    """Returns generator for accessing file content chunk-by-chunk"""
    try:
        with open(filename, 'rb') as f:
            for chunk in iter(lambda: f.read(chunk_size), b''):
                yield chunk
                pbar.update(len(chunk))
    except IOError:
        print(f"Unable to open '{filename}'.", file=sys.stderr)


def hash_file(path: Path, pbar: tqdm) -> str:
    """Returns checksum of file content"""
    x = xxhash.xxh3_128()
    for chunk in slurp(path, pbar):
        x.update(chunk)
    return x.hexdigest()


def hash_compare_files(a_path: Path, b_path: Path, pbar: tqdm) -> Tuple[str, str, bool]:
    """Return checksums of two files, and a boolean indicating if these files have identical content.

    Can return 'not equal' even when hashes collide.
    """
    a_x = xxhash.xxh3_128()
    b_x = xxhash.xxh3_128()
    eq = True
    for chunk in itertools.zip_longest(slurp(a_path, pbar), slurp(b_path, pbar)):
        a_x.update(chunk[0] or b'')
        b_x.update(chunk[1] or b'')
        if chunk[0] != chunk[1]:
            eq = False
    return a_x.hexdigest(), b_x.hexdigest(), eq


def hash_tree(path: Path, pbar: tqdm) -> Tuple[Union[Index, str], int]:
    """Calculate index of a path recursively"""
    if path.is_dir():
        i = Index()
        size = 0
        for entry in walk(path):
            i[entry.path.relative_to(path)] = hash_file(entry.path, pbar)
            size += entry.size
        return i, size
    elif path.is_file():
        return hash_file(path, pbar), path.stat().st_size
    else:
        raise NotImplementedError(f"Unknown {path}")


def cp(source: Path, target: Path, pbar: tqdm):
    assert os.path.exists(source), "can't copy, doesn't exist (internal error)"
    assert not os.path.exists(target), "remove explicitly first (internal error)"
    for entry in walk(source):
        dst_f = target / entry.path.relative_to(source)
        dst_f.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(entry.path, dst_f)
        pbar.update(entry.size)


def rm(target: os.PathLike):
    assert os.path.exists(target), "can't remove, doesn't exist (internal error)"
    if os.path.isdir(target):
        shutil.rmtree(target)
    elif os.path.isfile(target):
        os.remove(target)
    else:  # pragma: no cover
        raise ValueError(f"Unknown thing {target}")


def yesno(prompt: str, default: bool = True) -> bool:
    """Presents user with the prompt until it gets an answer"""
    while True:
        answer = input(prompt + (" [Y/n] " if default else " [y/N] "))
        if answer.strip() == "":
            return default
        if answer.strip().lower() in ["y", "yes"]:
            return True
        if answer.strip().lower() in ["n", "no"]:
            return False
