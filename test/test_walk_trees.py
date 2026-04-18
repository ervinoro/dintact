import os
import sys
import tempfile
import unittest
from pathlib import Path, PurePath
from unittest import mock

from changes import (Added, AddedAppeared, AddedCopied, Appeared, Corrupted,
                     Lost, Modified, ModifiedCopied, ModifiedCorrupted,
                     ModifiedLost, Moved, Removed, RemovedCorrupted,
                     RemovedLost)
from dintact import find_moveds, ignore_index, walk_trees
from index import Index


class TestWalkTrees(unittest.TestCase):
    def test_bundled_folder(self):
        os.chdir(sys.path[0])
        pbar = mock.MagicMock()
        changes = walk_trees(
            PurePath(),
            Index(Path('cold')),
            Path('hot'),
            Path('cold'),
            pbar
        )
        ignore_index(changes)
        find_moveds(changes)
        self.assertEqual(sorted([
            ModifiedCopied(PurePath('ModifiedCopied.txt'), Index()),
            Modified(PurePath('Modified.txt'), Index()),
            Corrupted(PurePath('Corrupted.txt')),
            ModifiedCorrupted(PurePath('ModifiedCorrupted.txt'), Index()),
            AddedCopied(PurePath('AddedCopied.txt'), Index()),
            AddedAppeared(PurePath('AddedAppeared.txt'), Index()),
            Lost(PurePath('Lost.txt')),
            ModifiedLost(PurePath('ModifiedLost.txt'), Index()),
            Added(PurePath('Added.txt'), Index()),
            Removed(PurePath('Removed.txt'), '3c15f2cb2622b0c2d450322224329613'),
            RemovedCorrupted(PurePath('RemovedCorrupted.txt'), '3c15f2cb2622b0c2d450322224329613'),
            Appeared(PurePath('Appeared.txt')),
            RemovedLost(PurePath('RemovedLost.txt')),
            ModifiedLost(PurePath('ModifiedLost'), Index()),
            Lost(PurePath('Lost')),
            Added(PurePath('Added'), Index()),
            RemovedCorrupted(PurePath('RemovedCorrupted'), Index()),
            Removed(PurePath('Removed'), Index()),
            Appeared(PurePath('Appeared')),
            RemovedLost(PurePath('RemovedLost')),
            Moved(PurePath('Moved2.txt'), 'f5c0e7635de66b6379b7945d4c474ecd',
                  Removed(PurePath('Moved1.txt'), 'f5c0e7635de66b6379b7945d4c474ecd')),
            Moved(PurePath('Moved2'), Index(),
                  Removed(PurePath('Moved1'), Index())),
        ], key=repr), sorted(changes, key=repr))


class TestCollisions(unittest.TestCase):
    """Type-collision cases between filesystem and index.

    These pin the invariant that walk_trees must refuse to produce changes
    when hot, cold, or the index disagree about whether a name is a file or
    a directory — a collision silently classified as a regular change is a
    data-loss hazard (apply() could rm a directory expecting a file, or
    cp over a directory expecting a file).
    """

    def _setup(self, tmp: Path):
        hot = tmp / 'hot'
        cold = tmp / 'cold'
        hot.mkdir()
        cold.mkdir()
        return hot, cold

    def test_compare_dirs_raises_on_fs_file_vs_fs_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            hot, cold = self._setup(Path(tmp))
            (hot / 'x').write_bytes(b'file-on-hot')
            (cold / 'x').mkdir()
            (cold / 'x' / 'inner.txt').write_bytes(b'inner')
            index = Index()
            with self.assertRaises(NotImplementedError):
                walk_trees(PurePath(), index, hot, cold, mock.MagicMock())

    @unittest.expectedFailure
    def test_compare_dirs_raises_when_index_is_index_but_fs_is_file(self):
        # Un-marked in C3, which adds the symmetric isinstance check in the
        # matched-child branch of _compare_dirs. On current code, this
        # scenario silently returns ModifiedCopied, rewriting the index
        # with a file hash and discarding the sub-tree record.
        with tempfile.TemporaryDirectory() as tmp:
            hot, cold = self._setup(Path(tmp))
            (hot / 'x').write_bytes(b'same')
            (cold / 'x').write_bytes(b'same')
            index = Index()
            sub = Index()
            sub[PurePath('inner.txt')] = 'deadbeef'
            index[PurePath('x')] = sub
            with self.assertRaises(NotImplementedError):
                walk_trees(PurePath(), index, hot, cold, mock.MagicMock())

    def test_compare_dirs_raises_when_index_is_hash_but_fs_is_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            hot, cold = self._setup(Path(tmp))
            (hot / 'x').mkdir()
            (hot / 'x' / 'a.txt').write_bytes(b'a')
            (cold / 'x').mkdir()
            (cold / 'x' / 'a.txt').write_bytes(b'a')
            index = Index()
            index[PurePath('x')] = 'deadbeef'
            with self.assertRaises(NotImplementedError):
                walk_trees(PurePath(), index, hot, cold, mock.MagicMock())


class TestEmptyDirs(unittest.TestCase):
    def test_compare_dirs_ignores_empty_dirs(self):
        # An empty directory on either side produces no change — is_relevant
        # filters it out before _compare_dirs sees it.
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            hot = tmp / 'hot'
            cold = tmp / 'cold'
            hot.mkdir()
            cold.mkdir()
            (hot / 'empty_only_in_hot').mkdir()
            (cold / 'empty_only_in_cold').mkdir()
            index = Index()
            changes = walk_trees(PurePath(), index, hot, cold, mock.MagicMock())
            self.assertEqual([], changes)


if __name__ == "__main__":
    unittest.main()
